//! Три сети детектора «ривер» против одной, сложенной из них (`TcnModel::pack`): где
//! сработали и сколько процессора ушло. Фильтры программы те же, без VAD-проверки engine.rs.
//!
//!     wake_pack_probe <wav или папка> [<wav или папка> ...]
//!
//! `MAIN=<файл>` — другие первые веса (например, личная подстройка), `OUT=<файл>` — записать
//! сложенную сеть (RKW3): с неё начинается дообучение. `NEW=<файл>` — вместо сложенной взять
//! дообученную, `VERIFY=0.38` — её порог второй ступени. `GAIN_DB=-20` — сделать звук тише.

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use reever_lib::kws::TcnModel;
use reever_lib::speech::WakeSpotter;
use reever_lib::wake::{AcousticWakeSpotter, Combine, ENSEMBLE_VERIFY_THRESHOLD};
use sherpa_onnx::LinearResampler;

/// Кусок звука, который программа отдаёт детектору, — 20 мс.
const CHUNK: usize = 320;
/// Одно и то же срабатывание, если разошлось не больше чем на столько, мс.
const SAME_MS: usize = 40;

fn read(path: &Path, gain: f32) -> Option<Vec<i16>> {
    let wave = sherpa_onnx::Wave::read(path.to_string_lossy().as_ref())?;
    let samples = if wave.sample_rate() == 16_000 {
        wave.samples().to_vec()
    } else {
        LinearResampler::create(wave.sample_rate(), 16_000)?.resample(wave.samples(), true)
    };
    Some(samples.iter().map(|x| ((x * gain).clamp(-1.0, 1.0) * 32_767.0) as i16).collect())
}

fn wavs(path: &Path, out: &mut Vec<PathBuf>) {
    if path.is_file() {
        out.push(path.to_path_buf());
        return;
    }
    let Ok(entries) = std::fs::read_dir(path) else { return };
    for path in entries.flatten().map(|entry| entry.path()) {
        if path.is_dir() || path.extension().is_some_and(|e| e.eq_ignore_ascii_case("wav")) {
            wavs(&path, out);
        }
    }
}

/// Время срабатываний, мс, и сколько считали.
fn run(spotter: &mut AcousticWakeSpotter, pcm: &[i16]) -> (Vec<usize>, Duration) {
    spotter.reset();
    let started = Instant::now();
    let fires = pcm
        .chunks(CHUNK)
        .enumerate()
        .filter_map(|(i, chunk)| spotter.feed(chunk).then_some((i + 1) * CHUNK / 16))
        .collect();
    (fires, started.elapsed())
}

/// Срабатывания `a`, которым нет пары в `b`.
fn alone(a: &[usize], b: &[usize]) -> usize {
    a.iter().filter(|x| !b.iter().any(|y| x.abs_diff(*y) <= SAME_MS)).count()
}

fn main() -> anyhow::Result<()> {
    let wake = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources/wake");
    let main = std::env::var("MAIN").map(PathBuf::from).unwrap_or_else(|_| wake.join("river-ru-en.bin"));
    let (partner, verify) = (wake.join("river.bin"), wake.join("verify-ru-en.bin"));
    let gain_db: f32 = std::env::var("GAIN_DB").ok().and_then(|v| v.parse().ok()).unwrap_or(0.0);

    let mut three = AcousticWakeSpotter::new(&main)?.with_verifier(&verify)?.with_partner(&partner, 1.0)?;
    three.set_combine(Combine::Logit);
    three.set_verify_threshold(ENSEMBLE_VERIFY_THRESHOLD);

    let packed = TcnModel::pack(&[&TcnModel::load(&main)?, &TcnModel::load(&partner)?], &TcnModel::load(&verify)?)?;
    if let Ok(out) = std::env::var("OUT") {
        std::fs::write(&out, packed.to_bytes())?;
        println!("written {out}");
    }
    let fresh = std::env::var("NEW").ok();
    let mut one = AcousticWakeSpotter::from_model(match &fresh {
        Some(path) => TcnModel::load(Path::new(path))?,
        None => packed,
    });
    let verify_at = std::env::var("VERIFY").ok().and_then(|v| v.parse().ok());
    one.set_verify_threshold(verify_at.unwrap_or(ENSEMBLE_VERIFY_THRESHOLD));

    let mut files = Vec::new();
    for arg in std::env::args().skip(1) {
        wavs(Path::new(&arg), &mut files);
    }
    files.sort();
    let (mut seconds, mut spent) = (0.0f64, [Duration::ZERO; 2]);
    let (mut fires, mut only) = ([0usize; 2], [0usize; 2]);
    for file in &files {
        let Some(pcm) = read(file, 10f32.powf(gain_db / 20.0)) else {
            println!("cannot read {}", file.display());
            continue;
        };
        seconds += pcm.len() as f64 / 16_000.0;
        let ((a, ta), (b, tb)) = (run(&mut three, &pcm), run(&mut one, &pcm));
        spent = [spent[0] + ta, spent[1] + tb];
        fires = [fires[0] + a.len(), fires[1] + b.len()];
        let differ = [alone(&a, &b), alone(&b, &a)];
        only = [only[0] + differ[0], only[1] + differ[1]];
        if differ != [0, 0] {
            println!("differ {}: three {a:?}, one {b:?}", file.display());
        }
    }
    println!("{} files, {seconds:.0} s of audio", files.len());
    for (k, name) in ["three networks", "one network"].iter().enumerate() {
        println!(
            "{name}: fired {} times ({} only here), {:.2} ms per second of audio",
            fires[k],
            only[k],
            spent[k].as_secs_f64() * 1000.0 / seconds.max(1e-9)
        );
    }
    Ok(())
}
