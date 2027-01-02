// Lit l'archive publique de Solana (files.old-faithful.net) bloc par bloc et ne garde que les achats et ventes de coins.
// moisson EPOQUE PLAGES.raw SORTIE FILS [BLOC_A BLOC_B]   ou   moisson --local FICHIER SORTIE
use memchr::memmem;
use std::collections::{BTreeMap, HashSet};
use std::fs::{File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering::*};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

type Cle = [u8; 32];
#[repr(C)]
#[derive(Clone, Copy)]
struct Trade { mint: u64, user: u64, slot: u32, tx: u16, fl: u16, prix: f32, liq: f32, base: f32, quote: f32 }
#[repr(C)]
#[derive(Clone, Copy)]
struct Naiss { mint: Cle, user: Cle, creator: Cle, slot: u32, ts: u32, tx: u16, mayhem: u8, pad: u8, nom: [u8; 24], sym: [u8; 12] }
// fl : 1 achat, 2 prix juste apres le trade (sinon moyen), 4 courbe pump, 8 prix en dollars, 16 mise en dollars, 32 frais payes par un autre, 64 mayhem, 128 fomo, 256.. sorte de marche (4 bits), 4096 plusieurs coins dans la transaction, 8192 mise lue dans le marche
/// SOL envoye d'un wallet a un autre (au moins 0,05), hors achats et ventes
#[repr(C)]
#[derive(Clone, Copy)]
struct Vire { de: u64, vers: u64, slot: u32, sol: f32 }
/// coin donne d'un wallet a un autre, sans paiement
#[repr(C)]
#[derive(Clone, Copy)]
struct Passe { mint: u64, de: u64, vers: u64, slot: u32, base: f32 }
#[derive(Default)]
struct Lot { v: Vec<Vire>, w: Vec<Passe>, t: Vec<Trade>, n: Vec<Naiss>, k: Vec<Cle>, vus: HashSet<u64>, sol: Vec<f32>, heure: (u32, u32), c: [u64; 10] }   // c : transactions, echecs, sans coin, trades, naissances, morceaux, illisibles, sans prix, blocs, trades minuscules

const AL: &[u8; 58] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
const fn inverse() -> [u8; 256] { let mut t = [255u8; 256]; let mut i = 0; while i < 58 { t[AL[i] as usize] = i as u8; i += 1; } t }
static INV: [u8; 256] = inverse();
fn d58(s: &[u8]) -> Option<Cle> {
    let mut o = [0u32; 8];
    for &c in s { let v = INV[c as usize]; if v == 255 { return None; } let mut r = v as u64; for w in o.iter_mut() { let t = *w as u64 * 58 + r; *w = t as u32; r = t >> 32; } if r != 0 { return None; } }
    let mut r = [0u8; 32]; for i in 0..8 { r[28 - 4 * i..32 - 4 * i].copy_from_slice(&o[i].to_be_bytes()); } Some(r)
}
fn k8(c: &Cle) -> u64 { u64::from_le_bytes(c[..8].try_into().unwrap()) }
fn u64a(b: &[u8], i: usize) -> u64 { u64::from_le_bytes(b[i..i + 8].try_into().unwrap()) }
fn u32a(b: &[u8], i: usize) -> u32 { u32::from_le_bytes(b[i..i + 4].try_into().unwrap()) }
fn var(b: &[u8], i: &mut usize) -> Option<u64> { let (mut n, mut s) = (0u64, 0); loop { let c = *b.get(*i)?; *i += 1; n |= ((c & 127) as u64) << s; s += 7; if c < 128 { return Some(n); } if s > 63 { return None; } } }
// CBOR : tete (genre, valeur)
fn tete(b: &[u8], i: &mut usize) -> Option<(u8, u64)> {
    let t = *b.get(*i)?; *i += 1; let v = (t & 31) as u64;
    let v = match v { 24 => { let x = *b.get(*i)? as u64; *i += 1; x } 25 => { let x = u16::from_be_bytes(b.get(*i..*i + 2)?.try_into().ok()?) as u64; *i += 2; x } 26 => { let x = u32::from_be_bytes(b.get(*i..*i + 4)?.try_into().ok()?) as u64; *i += 4; x } 27 => { let x = u64::from_be_bytes(b.get(*i..*i + 8)?.try_into().ok()?); *i += 8; x } x => x };
    Some((t >> 5, v))
}
fn passe(b: &[u8], i: &mut usize) -> Option<()> { let (m, v) = tete(b, i)?; match m { 2 | 3 => { *i += v as usize; } 4 => for _ in 0..v { passe(b, i)?; }, 5 => for _ in 0..2 * v { passe(b, i)?; }, 6 => passe(b, i)?, _ => {} } if *i <= b.len() { Some(()) } else { None } }
/// DataFrame : (octets, en plusieurs morceaux ?)
fn cadre<'a>(b: &'a [u8], i: &mut usize) -> Option<(&'a [u8], bool)> {
    let (m, n) = tete(b, i)?; if m != 4 || n < 5 { return None; } passe(b, i)?; passe(b, i)?; passe(b, i)?; let (g, total) = tete(b, i)?; let plus = g == 0 && total > 1; let (m, l) = tete(b, i)?; if m != 2 { return None; }
    let d = b.get(*i..*i + l as usize)?; *i += l as usize; for _ in 5..n { passe(b, i)?; } Some((d, plus))
}
/// Comptes ecrits dans la transaction, et nombre de signataires
fn comptes(t: &[u8]) -> Option<(&[u8], usize)> {
    if *t.first()? == 0x81 { let (ns, nk) = (t[1] as usize, *t.get(41)? as usize); return Some((t.get(42..42 + 32 * nk)?, ns)); }
    let mut i = 0; let n = var(t, &mut i)? as usize; i += 64 * n; if *t.get(i)? & 128 != 0 { i += 1; }
    let ns = *t.get(i)? as usize; i += 3; let nk = var(t, &mut i)? as usize; Some((t.get(i..i + 32 * nk)?, ns))
}
struct Solde<'a> { idx: u32, mint: &'a [u8], owner: &'a [u8], dec: u32, avant: u64, apres: u64 }
fn solde<'a>(b: &'a [u8]) -> Option<(u32, &'a [u8], &'a [u8], u32, u64)> {
    let (mut i, mut idx, mut mint, mut owner, mut dec, mut q): (usize, u32, &[u8], &[u8], u32, u64) = (0, 0, &[], &[], 0, 0);
    while i < b.len() {
        let k = var(b, &mut i)?;
        match (k >> 3, k & 7) {
            (1, 0) => idx = var(b, &mut i)? as u32,
            (n, 2) => { let l = var(b, &mut i)? as usize; let v = b.get(i..i + l)?; i += l;
                match n { 2 => mint = v, 4 => owner = v, 3 => { let mut j = 0; while j < v.len() { let k = var(v, &mut j)?; match (k >> 3, k & 7) { (2, 0) => dec = var(v, &mut j)? as u32, (3, 2) => { let l = var(v, &mut j)? as usize; for &c in v.get(j..j + l)? { q = q.wrapping_mul(10).wrapping_add((c - b'0') as u64); } j += l; } (_, 0) => { var(v, &mut j)?; } (_, 1) => j += 8, (_, 2) => { let l = var(v, &mut j)? as usize; j += l; } (_, 5) => j += 4, _ => return None } } } _ => {} } }
            (_, 0) => { var(b, &mut i)?; } (_, 1) => i += 8, (_, 5) => i += 4, _ => return None,
        }
    }
    Some((idx, mint, owner, dec, q))
}
fn lamports(p: &[u8], n: usize) -> u64 { let mut i = 0; for _ in 0..n { if var(p, &mut i).is_none() { return 0; } } var(p, &mut i).unwrap_or(0) }
const SOL: &[u8] = b"So11111111111111111111111111111111111111112";
/// 0 : un coin ; 1 : SOL ; 2 : dollar
fn monnaie(m: &[u8]) -> u8 { match m { SOL => 1, b"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v" | b"Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB" | b"USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB" | b"2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo" | b"USDSwr9ApdHk5bvJKMjzff41FfuX8bSxdKcR81vTwcA" => 2, _ => 0 } }
fn sorte(owner: &[u8], cles: &[&[u8]]) -> u16 {
    match owner { b"5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1" => return 3, b"GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL" => return 4, b"WLHv2UAZm6z4KyaaELi5pjdbJh6RESMva1Rnn8pJVVh" => return 5, b"FhVo3mqL8PW5pH5U2CN4XE33DokiyZnUwuGpH2hmHLuM" => return 6, b"HLnpSz9h2S4hiLQ43rnSD9XkcUThA7B8hQMKmDaiTLcC" => return 7, _ => {} }
    let mut s = 0u16; let mut rang = 99;
    for k in cles { for (r, (p, v)) in PROG.iter().enumerate() { if r < rang && k[..8] == p[..8] { rang = r; s = *v; } } } s
}
static PROG: std::sync::LazyLock<Vec<(Cle, u16)>> = std::sync::LazyLock::new(|| [("pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA", 2u16), ("LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", 8), ("whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", 10), ("CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK", 11), ("Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB", 9), ("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P", 1)].iter().map(|(a, v)| (d58(a.as_bytes()).unwrap(), *v)).collect());
static FOMO: std::sync::LazyLock<Cle> = std::sync::LazyLock::new(|| d58(b"AgmLJBMDCqWynYnQiPCuj9ewsNNsBJXyzoUhD9LJzN51").unwrap());

struct Outil { z: zstd::bulk::Decompressor<'static>, m: Vec<u8>, ev: memmem::Finder<'static> }
const EV: [u8; 8] = [0xe4, 0x45, 0xa5, 0x2e, 0x51, 0xcb, 0x9a, 0x1d];
impl Outil { fn new() -> Self { Outil { z: zstd::bulk::Decompressor::new().unwrap(), m: Vec::with_capacity(1 << 20), ev: memmem::Finder::new(&EV).into_owned() } } }

fn virements(l: &mut Lot, slot: u32, tx: &[u8], pre: &[u8], post: &[u8], frais: u64) -> Option<()> {
    let (mut i, mut j, mut n, mut nd) = (0usize, 0usize, 0usize, 0usize); let mut d = [(0usize, 0i64); 12];
    while i < pre.len() && j < post.len() { let a = var(pre, &mut i)?; let b = var(post, &mut j)?; let x = b as i64 - a as i64 + if n == 0 { frais as i64 } else { 0 }; if x.unsigned_abs() >= 50_000_000 { if nd == 12 { return None; } d[nd] = (n, x); nd += 1; } n += 1; }
    if nd < 2 { return None; } let d = &d[..nd]; let mut don = d.iter().filter(|x| x.1 < 0); let g = don.next()?.0; if don.next().is_some() { return None; }
    let (fixes, ns) = comptes(tx)?; if g >= ns { return None; } let k = |i: usize| fixes.get(32 * i..32 * i + 8).map(|b| u64a(b, 0)); let de = k(g)?;
    for (r, x) in d { if *x > 0 { if let Some(vers) = k(*r) { l.v.push(Vire { de, vers, slot, sol: *x as f32 / 1e9 }); } } } Some(())
}
fn noter(l: &mut Lot, c: &Cle) -> u64 { let k = k8(c); if l.vus.insert(k) { l.k.push(*c); } k }
fn transaction(o: &mut Outil, l: &mut Lot, slot: u32, idx: u16, tx: &[u8], zm: &[u8]) -> Option<()> {
    l.c[0] += 1;
    let taille = if zm.starts_with(&[0x28, 0xb5, 0x2f, 0xfd]) { zstd::zstd_safe::get_frame_content_size(zm).ok().flatten().unwrap_or(8 << 20) as usize } else { 0 };
    let mut tampon = std::mem::take(&mut o.m); tampon.clear();
    if taille > 0 { if tampon.capacity() < taille { tampon.reserve(taille); } if o.z.decompress_to_buffer(zm, &mut tampon).is_err() { o.m = tampon; return None; } } else { tampon.extend_from_slice(zm); }
    let r = lire(o, l, slot, idx, tx, &tampon); o.m = tampon; r
}
fn lire(o: &Outil, l: &mut Lot, slot: u32, idx: u16, tx: &[u8], m: &[u8]) -> Option<()> {
    let (mut i, mut frais, mut pre, mut post): (usize, u64, &[u8], &[u8]) = (0, 0, &[], &[]); let mut s: Vec<Solde> = Vec::with_capacity(16); let mut plus: Vec<&[u8]> = Vec::new(); let mut lus: Vec<&[u8]> = Vec::new();
    while i < m.len() {
        let k = var(m, &mut i)?;
        match (k >> 3, k & 7) {
            (1, _) => { l.c[1] += 1; return Some(()); }                       // transaction echouee
            (2, 0) => frais = var(m, &mut i)?,
            (n, 2) => { let q = var(m, &mut i)? as usize; let v = m.get(i..i + q)?; i += q;
                match n { 3 => pre = v, 4 => post = v, 12 => plus.push(v), 13 => lus.push(v),
                    7 | 8 => { let (a, mint, owner, dec, q) = solde(v)?; if let Some(x) = s.iter_mut().find(|x| x.idx == a && x.mint == mint) { if n == 7 { x.avant = q } else { x.apres = q; x.owner = owner } } else { s.push(Solde { idx: a, mint, owner, dec, avant: if n == 7 { q } else { 0 }, apres: if n == 8 { q } else { 0 } }); } } _ => {} } }
            (_, 0) => { var(m, &mut i)?; } (_, 1) => i += 8, (_, 5) => i += 4, _ => return None,
        }
    }
    // evenements de pump.fun : naissances, et reserves exactes apres chaque trade
    let mut ev: Vec<(Cle, f64, f64, bool)> = Vec::new();
    if s.iter().any(|x| x.mint.ends_with(b"pump") || monnaie(x.mint) == 0) { for p in o.ev.find_iter(m) { let d = &m[p..]; if d.len() < 145 { continue; }
        match d[8..16] {
            [0xbd, 0xdb, 0x7f, 0xd3, 0x4e, 0xe6, 0x61, 0xee] => { let mut may = false; let mut autre = false; let f = 16 + 32 + 17 + 32 + 8 + 32 + 32 + 16 + 32 + 16 + 33;
                if d.len() > f + 4 { let q = u32a(d, f) as usize; if q < 64 && d.len() > f + 4 + q { may = d[f + 4 + q] == 1; let f3 = f + 4 + q + 33; if d.len() > f3 + 4 { let nb = u32a(d, f3) as usize; let f4 = f3 + 4 + 34 * nb.min(100); if nb <= 100 && d.len() >= f4 + 48 { autre = d[f4..f4 + 32].iter().any(|x| *x != 0); } } } }
                if !autre { let c: Cle = d[16..48].try_into().unwrap(); let e = (c, u64a(d, 105) as f64 / 1e9, u64a(d, 113) as f64 / 1e6, may); if let Some(x) = ev.iter_mut().find(|x| x.0 == c) { *x = e } else { ev.push(e) } } }
            [0x1b, 0x72, 0xa9, 0x4d, 0xde, 0xeb, 0x63, 0x76] => { let (mut j, mut ch): (usize, [&[u8]; 3]) = (16, [&[]; 3]); let mut bon = true;
                for x in ch.iter_mut() { if j + 4 > d.len() { bon = false; break; } let q = u32a(d, j) as usize; j += 4; if q > 1000 || j + q > d.len() { bon = false; break; } *x = &d[j..j + q]; j += q; }
                if bon && j + 201 <= d.len() { let c = |a: usize| -> Cle { d[a..a + 32].try_into().unwrap() }; let mut n = Naiss { mint: c(j), user: c(j + 64), creator: c(j + 96), slot, ts: u64a(d, j + 128) as u32, tx: idx, mayhem: d[j + 200], pad: 0, nom: [0; 24], sym: [0; 12] };
                    let (a, b) = (ch[0].len().min(23), ch[1].len().min(11)); n.nom[..a].copy_from_slice(&ch[0][..a]); n.sym[..b].copy_from_slice(&ch[1][..b]); l.n.push(n); l.c[4] += 1; } }
            _ => {} } } }
    s.retain(|x| x.avant != x.apres); let coins = s.iter().any(|x| monnaie(x.mint) == 0); let d = |x: &Solde| (x.apres as f64 - x.avant as f64) / 10f64.powi(x.dec as i32);
    if !coins || s.len() >= 2 && l.sol.len() < 40 {                             // prix du SOL en dollars : un marche SOL / dollar
        for a in s.iter().filter(|x| monnaie(x.mint) == 1) { for b in s.iter().filter(|x| monnaie(x.mint) == 2 && x.owner == a.owner) { let (u, v) = (d(a), d(b)); if u * v < 0.0 && v.abs() > 200.0 { l.sol.push((v / u).abs() as f32); } } } }
    if !coins { l.c[2] += 1; if s.is_empty() { virements(l, slot, tx, pre, post, frais); } return Some(()); }
    let (fixes, ns) = comptes(tx)?; let mut cles: Vec<&[u8]> = fixes.chunks(32).collect(); for v in plus.iter().chain(lus.iter()) { cles.push(v); }
    let own: Vec<Cle> = s.iter().map(|x| d58(x.owner).unwrap_or([0; 32])).collect(); let sign = |k: &Cle| cles[..ns.min(cles.len())].iter().position(|c| c[..] == k[..]);
    let mut qui: Vec<(usize, &[u8], f64)> = Vec::new();                         // (signataire, coin, variation)
    for (x, w) in s.iter().zip(&own) { if monnaie(x.mint) != 0 { continue; } if let Some(p) = sign(w) { if let Some(q) = qui.iter_mut().find(|q| q.0 == p && q.1 == x.mint) { q.2 += d(x) } else { qui.push((p, x.mint, d(x))) } } }
    for j in 0..qui.len() {
        let (p, mint, v) = qui[j]; if v == 0.0 { continue; } let sg = v.signum(); let plusieurs = qui.iter().filter(|q| q.0 == p && q.2 != 0.0).count() > 1; let w: Cle = cles[p].try_into().ok()?; let cm = match d58(mint) { Some(c) => c, None => continue }; let mut fl: u16 = if sg > 0.0 { 1 } else { 0 };
        // ce que le trader a paye ou recu
        let (mut ts, mut tu) = ((lamports(post, p) as f64 - lamports(pre, p) as f64 + if p == 0 { frais as f64 } else { 0.0 }) / 1e9, 0.0); for (x, k) in s.iter().zip(&own) { if *k == w { match monnaie(x.mint) { 1 => ts += d(x), 2 => tu += d(x), _ => {} } } }
        // le marche : celui qui rend ou recoit ce coin, avec du SOL ou des dollars dans l'autre sens
        let mut c: Vec<(f64, usize)> = s.iter().enumerate().filter(|(q, x)| x.mint == mint && d(x) * sg < 0.0 && sign(&own[*q]).is_none()).map(|(q, x)| (d(x).abs(), q)).collect(); c.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap());
        let e = ev.iter().find(|e| e.0 == cm); let (mut prix, mut liq, mut dq, mut db) = (0f64, 0f64, 0f64, 0f64); let mut kind = 0u16;
        for (q, a) in c.iter().take(4) {
            if let Some((r, x)) = s.iter().enumerate().filter(|(r, x)| own[*r] == own[*a] && monnaie(x.mint) != 0 && d(x) * sg > 0.0).map(|(r, x)| (r, x)).max_by(|x, y| { let f = |z: &Solde| d(z).abs() * if monnaie(z.mint) == 1 { 60.0 } else { 1.0 }; f(x.1).partial_cmp(&f(y.1)).unwrap() }) {
                let _ = r; dq = d(x).abs(); db = *q; prix = dq / q; liq = x.apres as f64 / 10f64.powi(x.dec as i32); kind = sorte(s[*a].owner, &cles); if monnaie(x.mint) == 2 { fl |= 8; }
                if matches!(kind, 2 | 3 | 4) && s[*a].apres > 0 { let pm = liq / (s[*a].apres as f64 / 10f64.powi(s[*a].dec as i32)); if pm > prix * 0.4 && pm < prix * 2.5 { prix = pm; fl |= 2; } } break; }
            if let Some(r) = cles.iter().position(|k| k[..] == own[*a][..]) { let y = (lamports(post, r) as f64 - lamports(pre, r) as f64) / 1e9; if y * sg > 0.0 { dq = y.abs(); db = *q; prix = dq / q; liq = lamports(post, r) as f64 / 1e9; kind = sorte(s[*a].owner, &cles); break; } } }
        if let Some(e) = e { if e.2 > 0.0 && fl & 8 == 0 { prix = e.1 / e.2; liq = e.1; kind = 1; fl |= 6; if e.3 { fl |= 64; } } }
        let bs = ts * sg < 0.0 && ts.abs() > 1e-4; let bu = tu * sg < 0.0 && tu.abs() > 0.3; let mise;
        if !plusieurs && bu && (!bs || tu.abs() > ts.abs() * 30.0) { mise = tu.abs(); fl |= 16; } else if !plusieurs && bs { mise = ts.abs(); } else if db > 0.0 { mise = dq * (v.abs() / db).min(1.0); fl |= 8192; if fl & 8 != 0 { fl |= 16; } } else { l.c[7] += 1;
            let g: Vec<usize> = (0..s.len()).filter(|q| s[*q].mint == mint && d(&s[*q]) * sg < 0.0 && own[*q] != w).collect(); if g.len() <= 6 { for q in g { let (o, v) = (k8(&own[q]), k8(&w)); l.w.push(Passe { mint: k8(&cm), de: if sg < 0.0 { v } else { o }, vers: if sg < 0.0 { o } else { v }, slot, base: d(&s[q]).abs().min(qui[j].2.abs()) as f32 }); } }
            continue; }
        if prix == 0.0 { if fl & 8192 != 0 { l.c[7] += 1; continue; } prix = mise / v.abs(); if fl & 16 != 0 { fl |= 8; } }
        if mise < if fl & 16 != 0 { 0.3 } else { 0.005 } { l.c[9] += 1; continue; }
        if plusieurs { fl |= 4096; } if p != 0 { fl |= 32; if cles[0][..] == FOMO[..] { fl |= 128; } } fl |= kind << 8;
        let (mk, uk) = (noter(l, &cm), noter(l, &w)); l.t.push(Trade { mint: mk, user: uk, slot, tx: idx, fl, prix: prix as f32, liq: liq as f32, base: v.abs() as f32, quote: mise as f32 }); l.c[3] += 1;
    }
    Some(())
}
fn morceau(o: &mut Outil, b: &[u8]) -> Lot {
    let mut l = Lot::default(); let mut i = 0;
    while i < b.len() {
        let n = match var(b, &mut i) { Some(n) => n as usize, None => break }; if n < 37 || i + n > b.len() { l.c[6] += 1; break; } let d = &b[i + 36..i + n]; i += n; let mut j = 0;
        let (g, _) = match tete(d, &mut j) { Some(x) => x, None => { l.c[6] += 1; continue; } }; if g != 4 { l.c[6] += 1; continue; } let genre = tete(d, &mut j).map(|x| x.1).unwrap_or(99);
        if genre == 0 {
            let ok = (|| { let (tx, a) = cadre(d, &mut j)?; let (m, b) = cadre(d, &mut j)?; let slot = tete(d, &mut j)?.1; let idx = tete(d, &mut j).map(|x| x.1).unwrap_or(0); if a || b { l.c[5] += 1; return Some(()); } transaction(o, &mut l, slot as u32, idx.min(65535) as u16, tx, m) })(); if ok.is_none() { l.c[6] += 1; }
        } else if genre == 2 { l.c[8] += 1; if l.heure.0 == 0 { (|| { let slot = tete(d, &mut j)?.1; passe(d, &mut j)?; passe(d, &mut j)?; tete(d, &mut j)?; tete(d, &mut j)?; l.heure = (slot as u32, tete(d, &mut j)?.1 as u32); Some(()) })(); } }
    }
    l
}
fn octets<T: Copy>(v: &[T]) -> &[u8] { unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, std::mem::size_of_val(v)) } }
fn telecharger(url: &str, a: u64, n: u64, buf: &mut Vec<u8>) -> Result<(), String> {
    buf.clear(); let mut p = Command::new("curl").args(["-sS", "-f", "-m", "240", "--speed-limit", "400000", "--speed-time", "12", "-r", &format!("{}-{}", a, a + n - 1), url]).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| e.to_string())?;
    p.stdout.take().unwrap().read_to_end(buf).map_err(|e| e.to_string())?; let mut e = String::new(); let _ = p.stderr.take().unwrap().read_to_string(&mut e); let s = p.wait().map_err(|e| e.to_string())?;
    if s.success() && buf.len() as u64 == n { Ok(()) } else { Err(format!("{} octets sur {} ; {}", buf.len(), n, e.trim())) }
}
fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a[1] == "--local" { let b = std::fs::read(&a[2]).unwrap(); let t = Instant::now(); let l = morceau(&mut Outil::new(), &b); eprintln!("{:?} {:?} heure {:?} sol {:?} en {:?}", l.c, (l.t.len(), l.n.len(), l.k.len()), l.heure, &l.sol[..l.sol.len().min(5)], t.elapsed()); std::fs::write(format!("{}_t.bin", a[3]), octets(&l.t)).unwrap(); std::fs::write(format!("{}_n.bin", a[3]), octets(&l.n)).unwrap(); std::fs::write(format!("{}_k.bin", a[3]), octets(&l.k)).unwrap(); std::fs::write(format!("{}_v.bin", a[3]), octets(&l.v)).unwrap(); std::fs::write(format!("{}_w.bin", a[3]), octets(&l.w)).unwrap(); return; }
    let ep: u64 = a[1].parse().unwrap(); let r = std::fs::read(&a[2]).unwrap(); let sortie = a[3].clone(); let fils: usize = a[4].parse().unwrap(); let s0 = ep * 432000; let (da, db) = if a.len() > 6 { (a[5].parse::<u64>().unwrap(), a[6].parse::<u64>().unwrap()) } else { (s0, s0 + 432000) };
    let mut lots: Vec<(u64, u64, u64)> = Vec::new();                            // (premier bloc, position, taille)
    for s in da.max(s0)..db.min(s0 + 432000) { let i = 12 * (s - s0) as usize; let (o, n) = (u64a(&r, i), u32a(&r, i + 8) as u64); if n == 0 { continue; } match lots.last_mut() { Some(x) if x.1 + x.2 == o && x.2 < 40_000_000 => x.2 += n, _ => lots.push((s, o, n)) } }
    let url = format!("https://files.old-faithful.net/{0}/epoch-{0}.car", ep); let total: u64 = lots.iter().map(|x| x.2).sum(); let etat = format!("{}.etat", sortie);
    // reprise : on repart du dernier lot ecrit en entier
    let deja: Vec<u64> = std::fs::read_to_string(&etat).ok().map(|x| x.split_whitespace().filter_map(|y| y.parse().ok()).collect()).filter(|v: &Vec<u64>| v.len() == 7).unwrap_or(vec![0; 7]); let debut = deja[0] as usize;
    let ouvrir = |suf: &str, n: u64| { let mut f = OpenOptions::new().create(true).write(true).truncate(false).open(format!("{}_{}.bin", sortie, suf)).unwrap(); f.set_len(n).unwrap(); f.seek(SeekFrom::End(0)).unwrap(); f };
    let (mut ft, mut fn_, mut fk, mut fs) = (ouvrir("t", deja[1]), ouvrir("n", deja[2]), ouvrir("k", deja[3]), ouvrir("s", deja[4])); let (mut fv, mut fw) = (ouvrir("v", deja[5]), ouvrir("w", deja[6])); let mut vus: HashSet<u64> = HashSet::new(); { let mut b = Vec::new(); File::open(format!("{}_k.bin", sortie)).unwrap().read_to_end(&mut b).unwrap(); for c in b.chunks(32) { vus.insert(u64a(c, 0)); } }
    eprintln!("epoque {} : {} lots, {:.0} Go, reprise au lot {}", ep, lots.len(), total as f64 / 1e9, debut);
    let lots = Arc::new(lots); let suiv = Arc::new(AtomicUsize::new(debut)); let ecrit = Arc::new((Mutex::new(debut), Condvar::new())); let lus = Arc::new(AtomicU64::new(0)); let ratés = Arc::new(AtomicU64::new(0)); let (tx, rx) = mpsc::channel::<(usize, Lot)>(); let t0 = Instant::now();
    for _ in 0..fils { let (lots, suiv, ecrit, lus, ratés, tx, url) = (lots.clone(), suiv.clone(), ecrit.clone(), lus.clone(), ratés.clone(), tx.clone(), url.clone());
        std::thread::spawn(move || { let mut o = Outil::new(); let mut buf: Vec<u8> = Vec::with_capacity(48 << 20);
            loop { let i = suiv.fetch_add(1, SeqCst); if i >= lots.len() { return; } { let mut g = ecrit.0.lock().unwrap(); while i > *g + 4 * fils { g = ecrit.1.wait(g).unwrap(); } }
                let mut e = 0; while let Err(x) = telecharger(&url, lots[i].1, lots[i].2, &mut buf) { ratés.fetch_add(1, SeqCst); e += 1; if e > 12 { eprintln!("ABANDON lot {} : {}", i, x); std::process::exit(3); } if e > 1 { eprintln!("lot {} essai {} : {}", i, e, x); } std::thread::sleep(Duration::from_secs((1u64 << e.min(6)).min(60))); }
                lus.fetch_add(lots[i].2, SeqCst); let l = morceau(&mut o, &buf); if tx.send((i, l)).is_err() { return; } } }); }
    drop(tx); let mut attente: BTreeMap<usize, Lot> = BTreeMap::new(); let mut suivant = debut; let mut c = [0u64; 10]; let mut dit = Instant::now(); let mut pos = [deja[1], deja[2], deja[3], deja[4], deja[5], deja[6]];
    for (i, l) in rx { attente.insert(i, l);
        while let Some(mut l) = attente.remove(&suivant) {
            for j in 0..10 { c[j] += l.c[j]; } let k: Vec<Cle> = l.k.iter().filter(|x| vus.insert(k8(x))).copied().collect(); l.sol.sort_by(|a, b| a.partial_cmp(b).unwrap()); let m = if l.sol.is_empty() { 0.0 } else { l.sol[l.sol.len() / 2] }; let s = [l.heure.0, l.heure.1, m.to_bits(), l.t.len() as u32];
            ft.write_all(octets(&l.t)).unwrap(); fn_.write_all(octets(&l.n)).unwrap(); fk.write_all(octets(&k)).unwrap(); fs.write_all(octets(&s)).unwrap(); pos[0] += std::mem::size_of_val(&l.t[..]) as u64; pos[1] += std::mem::size_of_val(&l.n[..]) as u64; pos[2] += 32 * k.len() as u64; pos[3] += 16; fv.write_all(octets(&l.v)).unwrap(); fw.write_all(octets(&l.w)).unwrap(); pos[4] += std::mem::size_of_val(&l.v[..]) as u64; pos[5] += std::mem::size_of_val(&l.w[..]) as u64; suivant += 1;
            if suivant % 20 == 0 || suivant == lots.len() { let x = format!("{}.tmp", etat); std::fs::write(&x, format!("{} {} {} {} {} {} {}", suivant, pos[0], pos[1], pos[2], pos[3], pos[4], pos[5])).unwrap(); std::fs::rename(&x, &etat).unwrap(); } }
        { *ecrit.0.lock().unwrap() = suivant; ecrit.1.notify_all(); }
        if dit.elapsed() > Duration::from_secs(20) || suivant == lots.len() { dit = Instant::now(); let g = lus.load(SeqCst) as f64 / 1e9; eprintln!("lot {}/{} ; {:.0} Go a {:.0} Mo/s ; {:.2} M trades, {} naissances, {} cles, {:.2} M virements, {:.2} M dons ; rates {} ; {:?}", suivant, lots.len(), g, g * 1e3 / t0.elapsed().as_secs_f64(), c[3] as f64 / 1e6, c[4], vus.len(), pos[4] as f64 / 24e6, pos[5] as f64 / 32e6, ratés.load(SeqCst), c); } }
    if suivant == lots.len() { std::fs::write(format!("{}.fini", sortie), format!("{:?}", c)).unwrap(); eprintln!("FINI epoque {} en {:.0} s : {:?}", ep, t0.elapsed().as_secs_f64(), c); }
}
