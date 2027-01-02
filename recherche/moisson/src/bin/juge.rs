// Juge tous les traders : juge ranger EPOQUE   |   juge compter SORTIE EPOQUES...   |   juge positions SORTIE EPOQUES...
use std::collections::HashMap;
use std::io::{Read, Seek, SeekFrom, Write};
use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};
use std::sync::Mutex;
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Trade { mint: u64, user: u64, slot: u32, tx: u16, fl: u16, prix: f32, liq: f32, base: f32, quote: f32 }
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Pos { user: u64, mint: u64, s0: u32, s1: u32, mise: f32, rendu: f32, g4: f32, g10: f32, saut: f32, liq: f32, prix: f32, ouvert: f32, age: f32, g4b: f32, na: u8, nv: u8, rang: u8, kind: u8, fl: u16, pad: u16 }
const NP: usize = 64;
static DELAI: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(18);       // blocs entre l'achat du trader et le notre (18 = 4 s)
fn dl() -> u32 { DELAI.load(std::sync::atomic::Ordering::Relaxed) }
const NT: usize = 16;                    // traits par position
type Traits = [f32; NT];
fn oct<T: Copy>(v: &[T]) -> &[u8] { unsafe { std::slice::from_raw_parts(v.as_ptr() as *const u8, std::mem::size_of_val(v)) } }
fn lire<T: Copy + Default>(f: &str, a: u64, n: usize) -> Vec<T> { let mut v = vec![T::default(); n]; let mut h = std::fs::File::open(f).unwrap_or_else(|e| panic!("{f} : {e}")); h.seek(SeekFrom::Start(a * std::mem::size_of::<T>() as u64)).unwrap(); let b = unsafe { std::slice::from_raw_parts_mut(v.as_mut_ptr() as *mut u8, n * std::mem::size_of::<T>()) }; h.read_exact(b).unwrap(); v }
fn taille(f: &str) -> u64 { std::fs::metadata(f).map(|m| m.len()).unwrap_or(0) }
fn ranger(e: &str) {
    let f = format!("dec/e{e}_t.bin"); let n = (taille(&f) / 40) as usize; let mut t: Vec<Trade> = lire(&f, 0, n); t.sort_unstable_by_key(|x| ((x.mint & 63) << 58 | x.mint >> 6, x.slot, x.tx));
    let mut idx = vec![0u64; NP + 1]; for x in &t { idx[(x.mint & 63) as usize + 1] += 1; } for i in 0..NP { idx[i + 1] += idx[i]; }
    let g = format!("dec/e{e}_r.bin"); std::fs::write(format!("{g}.tmp"), oct(&t)).unwrap(); std::fs::write(format!("dec/e{e}_r.idx"), oct(&idx)).unwrap(); assert_eq!(taille(&format!("{g}.tmp")), n as u64 * 40); std::fs::rename(format!("{g}.tmp"), &g).unwrap(); std::fs::remove_file(&f).unwrap(); println!("epoque {e} rangee : {n} trades");
}
fn part(e: &str, p: usize) -> Vec<Trade> { let i: Vec<u64> = lire(&format!("dec/e{e}_r.idx"), 0, NP + 1); lire(&format!("dec/e{e}_r.bin"), i[p], (i[p + 1] - i[p]) as usize) }
/// trades de chaque wallet : total, plus grosse journee, jours
fn compter(out: &str, eps: &[String]) {
    let suiv = AtomicUsize::new(0); let g: Mutex<HashMap<u64, (u32, u32, u32)>> = Mutex::new(HashMap::new());
    std::thread::scope(|s| { for _ in 0..3 { s.spawn(|| loop { let i = suiv.fetch_add(1, SeqCst); if i >= eps.len() { return; } let mut m: HashMap<u64, u32> = HashMap::new(); for p in 0..NP { for x in part(&eps[i], p) { *m.entry(x.user).or_default() += 1; } } let mut g = g.lock().unwrap(); for (u, n) in m { let e = g.entry(u).or_default(); e.0 += n; e.1 = e.1.max(n); e.2 += 1; } }); } });
    let g = g.into_inner().unwrap(); let v: Vec<(u64, u32, u32, u32, u32)> = g.into_iter().map(|(u, (a, b, c))| (u, a, b, c, 0)).collect(); let mut o = Vec::with_capacity(v.len() * 20); for (u, a, b, c, _) in &v { o.extend_from_slice(&u.to_le_bytes()); for x in [a, b, c] { o.extend_from_slice(&x.to_le_bytes()); } } std::fs::write(out, o).unwrap(); println!("{} wallets", v.len());
}
/// etat du coin juste avant un achat : hausses sur 15 s, 1, 5, 30 min, 3 h ; achats et ventes (nombre et SOL) sur 1 et 5 min ; trades depuis le debut ; prix / plus haut ; rang de l'acheteur ; plus gros achat des 5 min ; age depuis le premier trade vu
fn traits(g: &[Trade], cs: &Cours, haut: &[f32], i: usize) -> Traits {
    let t = g[i].slot; let p = g[i].prix; let h = |d: u32| { let x = cs.a(t.saturating_sub(d)); if x.is_nan() { 0.0 } else { p / x } }; let mut r = [0f32; NT]; for (k, d) in [70u32, 277, 1386, 8314, 49885].iter().enumerate() { r[k] = h(*d); }
    let (mut j, mut gros) = (i, 0f32); while j > 0 { j -= 1; let x = &g[j]; let d = t - x.slot; if d > 1386 || i - j > 4000 { break; } let a = x.fl & 1 == 1; if a { r[7] += 1.0; r[8] += x.quote; gros = gros.max(x.quote); if d <= 277 { r[5] += 1.0; r[6] += x.quote; } } else { r[11] += 1.0; r[12] += x.quote; if d <= 277 { r[9] += 1.0; r[10] += x.quote; } } }
    r[13] = i as f32; r[14] = if haut[i] > 0.0 { p / haut[i] } else { 1.0 }; r[15] = gros; r
}
#[derive(Default)]
struct Cours { s: Vec<u32>, p: Vec<f32>, l: Vec<f32>, f: Vec<f32> }
const NS: usize = 12;
/// Nos propres ventes, sans attendre le trader : gain apres 1, 5, 30 min, 3 h, 24 h ; meilleur prix des 24 h et quand (s) ; regles +50/-30 % en 1 h, +100/-40 % en 24 h, +200/-50 % en 24 h, vente a -30 % du plus haut en 24 h ; plus bas avant le plus haut
fn sorties(cs: &Cours, net: &[(u32, f32)], t0: u32, e4: f32, c: f32) -> [f32; NS] {
    let mut r = [0f32; NS]; let a = t0 + dl(); for (k, d) in [277u32, 1386, 8314, 49885, 399076].iter().enumerate() { r[k] = cs.a(a + d) / e4 * c - 1.0; }
    let regle = [(1.5f32, 0.7f32, 16628u32), (2.0, 0.6, 399076), (3.0, 0.5, 399076)]; let mut fait = [false; 4]; let (mut haut, mut quand, mut bas, mut basv) = (1f32, 0u32, 1f32, 1f32); let mut j = net.partition_point(|x| x.0 <= a);
    while j < net.len() && net[j].0 <= a + 399076 { let (t, p) = net[j]; j += 1; let q = p / e4; bas = bas.min(q); if q > haut { haut = q; quand = t - a; basv = bas; }
        for k in 0..3 { if !fait[k] { let (g, b, h) = regle[k]; if t > a + h { fait[k] = true; r[7 + k] = cs.a(a + h) / e4 * c - 1.0; } else if q * c >= g || q * c <= b { fait[k] = true; r[7 + k] = cs.a(t + dl()) / e4 * c - 1.0; } } }
        if !fait[3] && q <= haut * 0.7 { fait[3] = true; r[10] = cs.a(t + dl()) / e4 * c - 1.0; } if fait == [true; 4] && t > a + 16628 { break; } }
    for k in 0..3 { if !fait[k] { r[7 + k] = cs.a(a + regle[k].2) / e4 * c - 1.0; } } if !fait[3] { r[10] = cs.a(a + 399076) / e4 * c - 1.0; } r[5] = haut; r[6] = quand as f32 * 0.2165; r[11] = basv; r
}
/// Le gain avec les vraies regles du bot : il regarde chaque position toutes les 15 s et prend le gain des qu'elle vaut trois fois sa mise ; il vend la meme part que le trader des que celui-ci a vendu 25 % ou plus depuis notre derniere vente, et tout s'il ne reste pas un cinquieme de la mise
fn bot(cs: &Cours, net: &[(u32, f32)], t0: u32, e4: f32, c: f32, ventes: &[(u32, f32)], fin: f32) -> f32 {
    let a = t0 + dl(); let (mut reste, mut recu, mut g) = (1f32, 0f32, 1f32); let mut j = net.partition_point(|x| x.0 <= a);
    for i in 0..=ventes.len() { let lim = if i < ventes.len() { ventes[i].0 + dl() } else { u32::MAX };
        while j < net.len() && net[j].0 < lim { if net[j].1 / e4 * c >= 3.0 { let t = a + (net[j].0 - a + 69) / 70 * 70; if t >= lim { break; } if cs.a(t) / e4 * c >= 3.0 { return recu + reste * cs.a(t + 9) / e4 * c - 1.0; } while j < net.len() && net[j].0 <= t { j += 1; } } else { j += 1; } }
        if i < ventes.len() { g *= 1.0 - ventes[i].1; if 1.0 - g >= 0.25 { let v = (cs.a(lim) / e4 * c).min(3.0); if reste * g < 0.2 { return recu + reste * v - 1.0; } recu += reste * (1.0 - g) * v; reste *= g; g = 1.0; } } }
    recu + reste * fin - 1.0
}
impl Cours {
    /// plus gros argent vu dans le marche sur ce trade et les 63 suivants : quand une equipe retire l'argent, il reste petit ; quand un petit marche voisin passe, le gros revient
    fn prepare(&mut self) { let n = self.l.len(); self.f = vec![0.0; n]; let mut q: std::collections::VecDeque<usize> = std::collections::VecDeque::new(); for i in (0..n).rev() { while q.back().map_or(false, |&b| self.l[b] <= self.l[i]) { q.pop_back(); } q.push_back(i); while q[0] >= i + 64 { q.pop_front(); } self.f[i] = self.l[q[0]]; } }

    /// dernier prix connu au bloc t, en preferant les marches qui ont de l'argent
    fn a(&self, t: u32) -> f32 { let i = self.s.partition_point(|x| *x <= t); if i == 0 { return f32::NAN; } let d = i.saturating_sub(8); let m = self.l[d..i].iter().cloned().fold(0f32, f32::max); for j in (d..i).rev() { if self.l[j] >= m.min(self.f[j]) * 0.4 { return self.p[j]; } } self.p[i - 1] }
}
fn positions(out: &str, eps: &[String]) {
    let mut sol: Vec<(u32, f32)> = Vec::new(); for e in eps { let f = format!("dec/e{e}_s.bin"); let v: Vec<[u32; 4]> = lire(&f, 0, (taille(&f) / 16) as usize); for x in v { let p = f32::from_bits(x[2]); if x[0] > 0 && p > 5.0 && p < 1000.0 { sol.push((x[0], p)); } } } sol.sort_by_key(|x| x.0); let sol = &sol; let cours_sol = move |t: u32| -> f32 { let i = sol.partition_point(|x| x.0 <= t); let a = i.saturating_sub(2).min(sol.len() - 1); let b = (a + 5).min(sol.len()); let mut v: Vec<f32> = sol[a..b].iter().map(|x| x.1).collect(); v.sort_by(|a, b| a.partial_cmp(b).unwrap()); v[v.len() / 2] };
    let mut nais: HashMap<u64, (u64, u64, u32, bool)> = HashMap::new(); for e in eps { let f = format!("dec/e{e}_n.bin"); let mut b = Vec::new(); std::fs::File::open(&f).unwrap().read_to_end(&mut b).unwrap(); for x in b.chunks_exact(144) { let u = |i: usize| u64::from_le_bytes(x[i..i + 8].try_into().unwrap()); nais.insert(u(0), (u(32), u(64), u32::from_le_bytes(x[96..100].try_into().unwrap()), x[106] != 0)); } } let nais = &nais;
    let maxj: u32 = std::env::var("MAXJ").ok().and_then(|x| x.parse().ok()).unwrap_or(400); let famille = std::env::var("FAMILLE").is_ok(); let nomw = std::env::var("WALLETS").unwrap_or(format!("{out}_wallets.bin")); let b = std::fs::read(nomw).unwrap(); let mut hum: HashMap<u64, ()> = HashMap::new(); for x in b.chunks_exact(20) { let (n, mx) = (u32::from_le_bytes(x[8..12].try_into().unwrap()), u32::from_le_bytes(x[12..16].try_into().unwrap())); if n >= 4 && mx <= maxj { hum.insert(u64::from_le_bytes(x[..8].try_into().unwrap()), ()); } } let hum = &hum; println!("{} wallets a juger, {} naissances, {} prix du SOL", hum.len(), nais.len(), sol.len());
    let entree: f32 = std::env::var("ENTREE").ok().and_then(|x| x.parse().ok()).unwrap_or(0.08); // le bot ne copie pas un achat de moins de 5 $ : la position commence au premier achat qui les vaut
    let tout = std::env::var("TOUT").is_ok(); let debut = eps.iter().map(|e| e.parse::<u32>().unwrap()).min().unwrap() * 432000; let suiv = AtomicUsize::new(0); let fin = eps.iter().map(|e| e.parse::<u32>().unwrap()).max().unwrap() * 432000 + 432000; let avec = std::env::var("TRAITS").is_ok(); let sortie = Mutex::new((std::fs::File::create(format!("{out}_pos.bin")).unwrap(), 0u64, if avec { Some(std::fs::File::create(format!("{out}_traits.bin")).unwrap()) } else { None }, 0usize, if avec { Some(std::fs::File::create(format!("{out}_sorties.bin")).unwrap()) } else { None })); let c = 0.97f32 / 1.03;
    std::thread::scope(|sc| { for _ in 0..3 { sc.spawn(|| loop { let p = suiv.fetch_add(1, SeqCst); if p >= NP { return; }
        let mut t: Vec<Trade> = Vec::new(); for e in eps { t.extend(part(e, p)); } t.sort_by_key(|x| (x.mint, x.slot, x.tx)); let mut o: Vec<Pos> = Vec::new(); let mut ot: Vec<Traits> = Vec::new(); let mut os: Vec<[f32; NS]> = Vec::new(); let mut a = 0;
        while a < t.len() { let m = t[a].mint; let mut b = a; while b < t.len() && t[b].mint == m { b += 1; } let g = &mut t[a..b]; a = b; let ne = nais.get(&m); if ne.map(|x| x.3).unwrap_or(false) || g.iter().any(|x| x.fl & 64 != 0) || g.len() < 3 { continue; }
            for x in g.iter_mut() { if x.fl & 24 != 0 { let s = cours_sol(x.slot); if x.fl & 8 != 0 { x.prix /= s; x.liq /= s; } if x.fl & 16 != 0 { x.quote /= s; } } }      // tout en SOL
            let mut cs = Cours::default(); for x in g.iter() { if x.liq > 0.0 && x.prix > 0.0 { cs.s.push(x.slot); cs.p.push(x.prix); cs.l.push(x.liq); } } cs.prepare(); if cs.s.is_empty() { continue; } let pf = cs.a(fin); let nd = ne.map(|x| x.2).unwrap_or(0); let prem = g[0].slot; let vrai = ne.is_some() || g.iter().any(|x| matches!(x.fl >> 8 & 15, 1 | 5 | 6)) || prem < debut + 3_000; if famille && (ne.is_some() || prem < debut + 3_000 || vrai && !g.iter().any(|x| x.fl >> 8 & 15 == 6)) { continue; }
            let mut net: Vec<(u32, f32)> = Vec::new(); if avec { for k in 0..cs.s.len() { let m = cs.l[k.saturating_sub(7)..=k].iter().cloned().fold(0f32, f32::max); if cs.l[k] >= m.min(cs.f[k]) * 0.4 { net.push((cs.s[k], cs.p[k])); } } } let mut haut = vec![0f32; if avec { g.len() } else { 0 }]; if avec { let mut m = 0f32; for (k, x) in g.iter().enumerate() { haut[k] = m; if x.liq > 0.0 { m = m.max(x.prix); } } } let g: &[Trade] = g; let mut q: Vec<&Trade> = g.iter().filter(|x| hum.contains_key(&x.user)).collect(); q.sort_by_key(|x| x.user); let mut i = 0;
            while i < q.len() { let u = q[i].user; let mut j = i; while j < q.len() && q[j].user == u { j += 1; } let z = &q[i..j]; i = j; let mut k = 0; let mut rang = 0u8; let mut avant = 0f64;
                while k < z.len() { if z[k].fl & 1 == 0 { avant = (avant - z[k].base as f64).max(0.0); k += 1; continue; } if z[k].quote < entree { avant += z[k].base as f64; k += 1; continue; } let x0 = z[k]; let (e4, e10) = (cs.a(x0.slot + dl()), cs.a(x0.slot + 46)); let mut r = Pos { user: u, mint: m, s0: x0.slot, mise: x0.quote, na: 1, rang, prix: x0.prix, liq: x0.liq, saut: e4 / x0.prix, kind: (x0.fl >> 8 & 15) as u8, fl: x0.fl & 0xb0 | if let Some(n) = ne { if n.0 == u || n.1 == u { 1 } else { 0 } } else { 0 }, age: if nd > 0 { (x0.slot - nd) as f32 * 0.2165 } else { -((x0.slot - prem) as f32) * 0.2165 - 1.0 }, pad: vrai as u16, ..Default::default() };
                    let mut solde = x0.base as f64 + avant; avant = 0.0; let mut total = x0.quote; let mut part = 1f32; let (mut v4, mut v10) = (0f32, 0f32); let (mut p4, mut p10) = (1f32, 1f32); let mut vt: Vec<(u32, f32)> = Vec::new(); k += 1;
                    while k < z.len() { let x = z[k]; if x.fl & 1 == 1 { if solde <= x0.base as f64 * 0.02 { break; } solde += x.base as f64; if x.slot == x0.slot { r.mise += x.quote; } total += x.quote; r.na = r.na.saturating_add(1); k += 1; continue; }
                        let f = if solde > 0.0 { (x.base as f64 / solde).min(1.0) as f32 } else { 1.0 }; solde = (solde - x.base as f64).max(0.0); r.rendu += x.quote; r.nv = r.nv.saturating_add(1); r.s1 = x.slot; k += 1; part *= 1.0 - f; let (a4, a10) = (cs.a(x.slot + dl()) / e4 * c, cs.a(x.slot + 46) / e10 * c);
                        vt.push((x.slot, f)); for (v, p, g, cap) in [(&mut v4, &mut p4, a4, 3f32), (&mut v10, &mut p10, a10, 3f32)] { if *p <= 0.0 { continue; } if g >= cap { *v += *p * cap; *p = 0.0; } else { *v += *p * f * g; *p *= 1.0 - f; if *p < 0.02 { *p = 0.0; } } }
                        if part < 0.02 { part = 0.0; solde = 0.0; } }
                    let mort = !vrai; let fv = |e: f32, cap: f32| if mort { 0.0 } else { (pf / e * c).min(cap) }; r.ouvert = part; r.g4 = v4 + p4 * fv(e4, 3.0) - 1.0; r.g10 = if (v10 + p10 * fv(e10, 3.0)).is_finite() { total } else { f32::NAN };   // depuis la v7 : tout ce qu'il a mis en tout (mise = seulement ce qu'il met dans le bloc de son premier achat)
                    r.g4b = if avec { bot(&cs, &net, x0.slot, e4, c, &vt, fv(e4, 3.0)) } else { r.g4 }; let cap = if matches!(r.kind, 1 | 2) { r.prix * 6e10 } else { 0.0 }; if r.g4.is_finite() && r.g10.is_finite() && (tout || r.rang < 3 && r.fl & 1 == 0 && r.mise >= 0.05 && r.saut <= 1.15 && r.liq >= 25.0 && r.liq <= 1500.0 && cap <= 1e5) { o.push(r); if avec { let i0 = (x0 as *const Trade as usize - g.as_ptr() as usize) / std::mem::size_of::<Trade>(); ot.push(traits(g, &cs, &haut, i0)); os.push(sorties(&cs, &net, x0.slot, e4, c)); } } rang = rang.saturating_add(1); } } }
        let mut g = loop { let g = sortie.lock().unwrap(); if g.3 == p { break g; } drop(g); std::thread::sleep(std::time::Duration::from_millis(2)); }; g.3 += 1; g.0.write_all(oct(&o)).unwrap(); if let Some(f) = g.2.as_mut() { assert_eq!(o.len(), ot.len()); f.write_all(oct(&ot)).unwrap(); assert_eq!(os.len(), ot.len()); g.4.as_mut().unwrap().write_all(oct(&os)).unwrap(); } g.1 += o.len() as u64; }); } }); println!("{} positions de {} octets", sortie.lock().unwrap().1, std::mem::size_of::<Pos>());
}
const DE: [u32; 5] = [18, 70, 277, 1386, 3325];         // achat 4 s, 15 s, 1 min, 5 min, 12 min apres la naissance
/// un trade des 5 premieres minutes d'un coin : numero de la naissance dans SORTIE_nais.bin, blocs depuis la naissance, achat ou vente, marche, wallet, SOL, niveau (prix / prix de naissance)
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Prec { n: u32, dt: u16, achat: u8, kind: u8, user: u64, sol: f32, niveau: f32 }
/// Chaque naissance de coin pump.fun : ce qu'aurait donne un achat peu apres, ratés compris. SORTIE_nais.bin : mint, user, createur (u64), bloc (u32), trades et acheteurs de la 1re minute (u16), puis 49 f32 : SOL net de la 1re min, mise du createur, plus haut niveau, quand (s), [niveau, 8 sorties] x 5
fn naissances(out: &str, eps: &[String]) {
    let mut n: Vec<(u64, u64, u64, u32)> = Vec::new(); for e in eps { let b = std::fs::read(format!("dec/e{e}_n.bin")).unwrap(); for x in b.chunks_exact(144) { if x[106] != 0 { continue; } let u = |i: usize| u64::from_le_bytes(x[i..i + 8].try_into().unwrap()); n.push((u(0), u(32), u(64), u32::from_le_bytes(x[96..100].try_into().unwrap()))); } } n.sort_unstable_by_key(|x| (x.0 & 63, x.0, x.3)); n.dedup_by_key(|x| x.0); let n = &n; println!("{} naissances", n.len());
    let suiv = AtomicUsize::new(0); let sortie = Mutex::new((std::fs::File::create(format!("{out}_nais.bin")).unwrap(), 0usize, std::fs::File::create(format!("{out}_prec.bin")).unwrap(), 0u32)); let c = 0.97f32 / 1.03; const P0: f32 = 2.795_899e-8;
    std::thread::scope(|sc| { for _ in 0..3 { sc.spawn(|| loop { let p = suiv.fetch_add(1, SeqCst); if p >= NP { return; }
        let mut t: Vec<Trade> = Vec::new(); for e in eps { t.extend(part(e, p)); } t.sort_by_key(|x| (x.mint, x.slot, x.tx)); let mut o: Vec<u8> = Vec::new(); let mut op: Vec<Prec> = Vec::new(); let mut no = 0u32;
        for x in &n[n.partition_point(|x| (x.0 & 63) < p as u64)..n.partition_point(|x| (x.0 & 63) <= p as u64)] {
            let g = &t[t.partition_point(|y| y.mint < x.0)..t.partition_point(|y| y.mint <= x.0)]; if g.iter().any(|y| y.fl & 64 != 0) { continue; } let mut cs = Cours::default(); for y in g { if y.liq > 0.0 && y.prix > 0.0 && y.fl & 8 == 0 { cs.s.push(y.slot); cs.p.push(y.prix); cs.l.push(y.liq); } } cs.prepare();
            let mut net: Vec<(u32, f32)> = Vec::new(); for k in 0..cs.s.len() { let m = cs.l[k.saturating_sub(7)..=k].iter().cloned().fold(0f32, f32::max); if cs.l[k] >= m.min(cs.f[k]) * 0.4 { net.push((cs.s[k], cs.p[k])); } }
            let mut f = [0f32; 49]; let mut ach: Vec<u64> = Vec::new(); let mut nb = 0u16; for y in g { if y.slot > x.3 + 277 { break; } nb = nb.saturating_add(1); let q = if y.fl & 16 != 0 { 0.0 } else { y.quote }; if y.fl & 1 == 1 { ach.push(y.user); f[0] += q; if y.slot == x.3 && y.user == x.1 { f[1] += q; } } else { f[0] -= q; } } ach.sort_unstable(); ach.dedup();
            let mut h = (1f32, 0u32); for (s, p) in &net { if *s <= x.3 + 399076 && p / P0 > h.0 { h = (p / P0, s - x.3); } } f[2] = h.0; f[3] = h.1 as f32 * 0.2165;
            for (k, d) in DE.iter().enumerate() { let e = cs.a(x.3 + d); let i = 4 + 9 * k; if e.is_nan() { f[i] = 1.0; for q in 1..9 { f[i + q] = c - 1.0; } continue; } let r = sorties(&cs, &net, x.3 + d - dl(), e, c); f[i] = e / P0; f[i + 1..i + 5].copy_from_slice(&r[1..5]); f[i + 5..i + 9].copy_from_slice(&r[7..11]); }
            for y in g.iter().take_while(|y| y.slot <= x.3 + 1386).take(600) { op.push(Prec { n: no, dt: (y.slot - x.3.min(y.slot)) as u16, achat: (y.fl & 1) as u8, kind: (y.fl >> 8 & 15) as u8, user: y.user, sol: if y.fl & 16 != 0 { 0.0 } else { y.quote }, niveau: if y.fl & 8 != 0 { 0.0 } else { y.prix / P0 } }); } no += 1;
            o.extend_from_slice(&x.0.to_le_bytes()); o.extend_from_slice(&x.1.to_le_bytes()); o.extend_from_slice(&x.2.to_le_bytes()); o.extend_from_slice(&x.3.to_le_bytes()); o.extend_from_slice(&nb.to_le_bytes()); o.extend_from_slice(&(ach.len().min(65535) as u16).to_le_bytes()); o.extend_from_slice(oct(&f)); }
        loop { let mut g = sortie.lock().unwrap(); if g.1 == p { g.0.write_all(&o).unwrap(); let b = g.3; for q in op.iter_mut() { q.n += b; } g.2.write_all(oct(&op)).unwrap(); g.3 += no; g.1 += 1; break; } drop(g); std::thread::sleep(std::time::Duration::from_millis(2)); } }); } });
}
/// Les bassins PumpSwap des coins recents ont une reserve virtuelle de 17.584 SOL : le vrai prix est (SOL + 17.584) / coins. Le produit des deux cotes ne change presque pas d'un echange a l'autre : on garde l'hypothese (avec ou sans reserve) pour laquelle c'est vrai.
const VIRT: f64 = 17.584;
fn virtuel(e: &str) {
    let suiv = AtomicUsize::new(0); let i: Vec<u64> = lire(&format!("dec/e{e}_r.idx"), 0, NP + 1); let res: Mutex<Vec<Option<Vec<Trade>>>> = Mutex::new((0..NP).map(|_| None).collect()); let g = format!("dec/e{e}_r.bin"); let mut sortie = std::io::BufWriter::with_capacity(1 << 22, std::fs::File::create(format!("{g}.tmp")).unwrap()); let cpt = Mutex::new([0u64; 6]); let fait = AtomicUsize::new(0);
    std::thread::scope(|sc| { for _ in 0..3 { sc.spawn(|| loop { while suiv.load(SeqCst) > fait.load(SeqCst) + 6 { std::thread::sleep(std::time::Duration::from_millis(20)); } let p = suiv.fetch_add(1, SeqCst); if p >= NP { return; } let mut t = part(e, p); let mut n = [0u64; 6]; let mut a = 0;
            while a < t.len() { let m = t[a].mint; let mut b = a; while b < t.len() && t[b].mint == m { b += 1; } let v: Vec<usize> = (a..b).filter(|&k| { let x = &t[k]; x.fl >> 8 & 15 == 2 && x.fl & 2 != 0 && x.fl & 8 == 0 && x.fl & 16384 == 0 && x.liq > 0.0 && x.prix > 0.0 }).collect(); a = b; if v.is_empty() { continue; } n[0] += 1; n[1] += v.len() as u64;
                let x1: Vec<f64> = v.iter().map(|&k| t[k].liq as f64 / t[k].prix as f64).collect(); let y1: Vec<f64> = v.iter().map(|&k| t[k].liq as f64).collect(); let ka: Vec<f64> = (0..v.len()).map(|k| (y1[k] * x1[k]).ln()).collect(); let kb: Vec<f64> = (0..v.len()).map(|k| ((y1[k] + VIRT) * x1[k]).ln()).collect(); let lx: Vec<f64> = x1.iter().map(|x| x.ln()).collect();
                // un coin a parfois plusieurs bassins : chacun a son propre produit des deux cotes, qui bouge peu. Pour chaque bassin, on compare de combien il bouge en tout sous chaque hypothese
                struct Bas { kb: f64, ka: f64, lx: f64, sa: f64, sb: f64, vu: usize, paye: f64, np: u32 } let mut bas: Vec<Bas> = Vec::new(); let mut ou = vec![0usize; v.len()]; let mut vifs: Vec<usize> = Vec::new();
                for k in 0..v.len() { let mut best = (0.35f64, usize::MAX); for &q in &vifs { let d = (kb[k] - bas[q].kb).abs(); if d < best.0 { best = (d, q); } }
                    let q = if best.1 == usize::MAX { bas.push(Bas { kb: kb[k], ka: ka[k], lx: lx[k], sa: 0.0, sb: 0.0, vu: k, paye: 0.0, np: 0 }); vifs.push(bas.len() - 1); if vifs.len() > 8 { let z = (0..vifs.len()).min_by_key(|&z| bas[vifs[z]].vu).unwrap(); vifs.swap_remove(z); } bas.len() - 1 } else { best.1 };
                    let r = &mut bas[q]; let (da, db, d) = ((ka[k] - r.ka).abs(), (kb[k] - r.kb).abs(), (lx[k] - r.lx).abs()); if d > 2e-6 && da.min(db) < 0.004 + 0.03 * d { r.sa += da; r.sb += db; } r.ka = ka[k]; r.kb = kb[k]; r.lx = lx[k]; r.vu = k; ou[k] = q;
                    let t = &t[v[k]]; if t.base > 0.0 && t.fl & (16 | 8192) == 0 && t.quote > 0.02 { let b = t.base as f64; let vv = if t.fl & 1 == 1 { t.quote as f64 / 1.0125 * (x1[k] + b) / b - y1[k] } else { t.quote as f64 / 0.9875 * (x1[k] - b) / b - y1[k] }; r.paye += if vv > VIRT / 2.0 { 1.0 } else { -1.0 }; r.np += 1; } }
                for k in 0..v.len() { let r = &bas[ou[k]]; let sur = (r.sa - r.sb).abs() > 0.2 * (r.sa + r.sb) && r.sa + r.sb > 1e-5; if !sur { n[4] += 1; } let oui = if sur { r.sb < r.sa } else { r.paye > 0.0 }; if sur && r.np > 4 && (r.paye > 0.0) != oui { n[5] += 1; } if oui { let q = &mut t[v[k]]; q.prix = ((y1[k] + VIRT) / x1[k]) as f32; q.fl |= 16384; n[2] += 1; } } n[3] += bas.len() as u64; }
            let mut c = cpt.lock().unwrap(); for k in 0..6 { c[k] += n[k]; } drop(c); res.lock().unwrap()[p] = Some(t); }); }
        for p in 0..NP { loop { let x = res.lock().unwrap()[p].take(); if let Some(x) = x { sortie.write_all(oct(&x)).unwrap(); break; } std::thread::sleep(std::time::Duration::from_millis(5)); } fait.store(p + 1, SeqCst); } });
    sortie.flush().unwrap(); drop(sortie); assert_eq!(taille(&format!("{g}.tmp")), i[NP] * 40); std::fs::rename(format!("{g}.tmp"), &g).unwrap(); let c = cpt.into_inner().unwrap(); println!("epoque {e} : {} coins sur le grand marche, {} bassins, {} echanges, {} corriges ; {} par le prix paye, {} ou le prix paye dit le contraire", c[0], c[3], c[1], c[2], c[4], c[5]);
}
fn main() { let a: Vec<String> = std::env::args().collect(); if let Some(d) = std::env::var("DELAI").ok().and_then(|x| x.parse::<u32>().ok()) { DELAI.store(d, SeqCst); } match a[1].as_str() { "ranger" => ranger(&a[2]), "virtuel" => virtuel(&a[2]), "compter" => compter(&format!("{}_wallets.bin", a[2]), &a[3..]), "positions" => positions(&a[2], &a[3..]), "naissances" => naissances(&a[2], &a[3..]), _ => panic!("?") } }
