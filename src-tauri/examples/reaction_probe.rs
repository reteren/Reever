//! Через сколько Reever отвечает на «ривер напиши» и успевает ли модель за диктовкой.
//! Весь путь как в программе: детектор «ривер» → Engine → модель языкового пакета. Часы —
//! время звука; то, что воркер считает дольше звука, сдвигает их вперёд.
//!
//!   cargo run --release --example reaction_probe -- <папка> --model <папка модели> [--threads 4]
//!       [--only a_wait,g_repeat] [--no-live] [--eco] [--verbose] [--rtf]
//!
//! Полную скорость у Windows проба просит так же, как программа (`winutil::set_full_speed`);
//! `--eco` — не просить, как было раньше.
//! В папке — `manifest.json` (`file`, `command_end_ms` — когда договорена команда,
//! `text_ms` — отрезки диктуемого текста) и WAV 16 кГц mono; их делает
//! `scripts/gen-reaction.py`. `--rtf` — только скорость модели на кусках разной длины.

use std::cell::RefCell;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::time::Instant;

use reever_lib::asr::{Asr, AsrConfig};
use reever_lib::bilingual::LangMode;
use reever_lib::engine::{Engine, EngineConfig, EngineEvent};
use reever_lib::grammar::Grammar;
use reever_lib::speech::{samples, Timed, Transcriber};
use reever_lib::vad::SileroVad;
use reever_lib::wake;
use serde::Deserialize;

const CHUNK: usize = 320; // 20 мс

#[derive(Deserialize)]
struct Case {
    file: String,
    command_end_ms: f64,
    text_ms: Vec<[f64; 2]>,
}

/// Вызовы модели: (секунд звука, мс счёта).
type Calls = Rc<RefCell<Vec<(f64, f64)>>>;

struct Timing {
    asr: Asr,
    calls: Calls,
}

impl Timing {
    fn run<R>(&mut self, pcm: &[i16], job: impl FnOnce(&mut Asr) -> R) -> R {
        let started = Instant::now();
        let result = job(&mut self.asr);
        let spent = started.elapsed().as_secs_f64() * 1000.0;
        self.calls.borrow_mut().push((pcm.len() as f64 / 16_000.0, spent));
        result
    }
}

impl Transcriber for Timing {
    fn transcribe(&mut self, pcm: &[i16]) -> anyhow::Result<String> {
        self.run(pcm, |asr| asr.transcribe(pcm))
    }
    fn transcribe_timed(&mut self, pcm: &[i16]) -> anyhow::Result<Timed> {
        self.run(pcm, |asr| asr.transcribe_timed(pcm))
    }
    fn transcribe_verbatim(&mut self, pcm: &[i16]) -> anyhow::Result<String> {
        self.run(pcm, |asr| asr.transcribe_verbatim(pcm))
    }
}

fn read_wav(path: &Path) -> anyhow::Result<Vec<i16>> {
    let wave = sherpa_onnx::Wave::read(path.to_string_lossy().as_ref())
        .ok_or_else(|| anyhow::anyhow!("не прочитан {}", path.display()))?;
    anyhow::ensure!(wave.sample_rate() == 16_000, "нужен WAV 16 кГц: {}", path.display());
    Ok(wave.samples().iter().map(|s| (s.clamp(-1.0, 1.0) * 32_767.0) as i16).collect())
}

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().collect();
    let arg = |name: &str| args.iter().position(|v| v == name).and_then(|i| args.get(i + 1)).cloned();
    let dir = PathBuf::from(args.get(1).expect("папка со сценариями"));
    let model = PathBuf::from(arg("--model").expect("--model <папка модели>"));
    let threads: i32 = arg("--threads").map_or(Ok(4), |v| v.parse())?;
    let only: Option<Vec<String>> = arg("--only").map(|v| v.split(',').map(str::to_string).collect());
    let eco = args.iter().any(|a| a == "--eco");
    let verbose = args.iter().any(|a| a == "--verbose");
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let cases: Vec<Case> = serde_json::from_str(&std::fs::read_to_string(dir.join("manifest.json"))?)?;

    let mut asr = Asr::new(&AsrConfig { model_dir: model, num_threads: threads })?;
    if args.iter().any(|a| a == "--rtf") {
        if !eco {
            reever_lib::winutil::set_full_speed(true);
        }
        let case = cases.iter().max_by(|a, b| a.text_ms.len().cmp(&b.text_ms.len())).expect("сценарии");
        let audio = read_wav(&dir.join(&case.file))?;
        let from = samples(case.text_ms[0][0] as u32);
        asr.transcribe(&audio[from..from + 16_000])?;
        for seconds in [1usize, 2, 3, 5, 8, 12, 18, 24] {
            let mut spent = Vec::new();
            for shift in 0..5 {
                let start = from + shift * 1_600;
                let started = Instant::now();
                asr.transcribe(&audio[start..start + seconds * 16_000])?;
                spent.push(started.elapsed().as_secs_f64() * 1000.0);
            }
            spent.sort_by(f64::total_cmp);
            println!("{threads} потоков, {seconds:>2} с звука: {:>5.0} мс (макс {:.0})", spent[2], spent[4]);
        }
        return Ok(());
    }

    let calls: Calls = Rc::default();
    let grammar = Grammar::defaults();
    let mut engine = Engine::new(
        EngineConfig {
            wake_words: grammar.wake_words.clone(),
            dictation_live: !args.iter().any(|a| a == "--no-live"),
            ..EngineConfig::default()
        },
        Timing { asr, calls: calls.clone() },
        SileroVad::new(&root.join("resources/model/silero_vad.onnx"), 0.5)?,
    );
    // как в recognizer.rs: одна модель, детектор — связка с проверкой
    engine.set_bilingual(None, None, LangMode::Ru);
    engine.set_english_primary(true);
    engine.set_grammar(grammar);
    let actions = reever_lib::actions::load_actions(&root.join("resources/actions.json"));
    engine.set_known_targets(
        actions.iter().flat_map(|a| a.phrases.iter().chain(std::iter::once(&a.label)).map(|target| (target.clone(), a.id.clone()))),
    );
    let name = wake::weights_for(&["en", "ru"]);
    let mut spotter = wake::AcousticWakeSpotter::new(&root.join("resources").join(name))?;
    if let Some(verify) = wake::verifier_for(name) {
        spotter = spotter.with_verifier(&root.join("resources").join(verify))?;
    }
    if let Some(partner) = wake::partner_for(name) {
        spotter = spotter.with_partner(&root.join("resources").join(partner), 1.0)?;
        spotter.set_combine(wake::Combine::Logit);
        spotter.set_verify_threshold(wake::ENSEMBLE_VERIFY_THRESHOLD);
    }
    engine.set_wake_spotter(Some(Box::new(spotter)));

    println!("{:<22} {:>9} {:>9} {:>10} {:>9} {:>11}", "сценарий", "сигнал", "диктовка", "1-е слово", "отстал", "модель/звук");
    for case in &cases {
        let name = case.file.trim_end_matches(".wav");
        if only.as_ref().is_some_and(|list| !list.iter().any(|v| v == name)) {
            continue;
        }
        let audio = read_wav(&dir.join(&case.file))?;
        engine.reset();
        calls.borrow_mut().clear();
        let mut clock = 0.0f64;
        let mut behind = 0.0f64;
        let (mut signal, mut opened, mut first_text) = (None, None, None);
        let mut typed: Vec<String> = Vec::new();
        let mut lines = Vec::new();
        let mut seen_calls = 0;
        for (index, chunk) in audio.chunks(CHUNK).enumerate() {
            let audio_ms = ((index + 1) * CHUNK) as f64 / 16.0;
            engine.set_audio_caught_up(clock <= audio_ms);
            clock = clock.max(audio_ms);
            let started = Instant::now();
            let events = engine.push_audio(chunk);
            if !eco {
                reever_lib::winutil::set_full_speed(!engine.can_keep_warm());
            }
            clock += started.elapsed().as_secs_f64() * 1000.0;
            behind = behind.max(clock - audio_ms);
            if verbose {
                let calls = calls.borrow();
                for (seconds, ms) in &calls[seen_calls..] {
                    lines.push(format!("    {clock:>7.0} мс  · модель: {seconds:.2} с звука за {ms:.0} мс"));
                }
                seen_calls = calls.len();
            }
            for event in events {
                let at = clock - case.command_end_ms;
                match &event {
                    EngineEvent::WakeSpotted | EngineEvent::WakeHeard => {
                        signal.get_or_insert(at);
                    }
                    EngineEvent::DictationStart | EngineEvent::Command { .. } => {
                        signal.get_or_insert(at);
                        opened.get_or_insert(at);
                    }
                    EngineEvent::DictationPartial(text, _) if !text.trim().is_empty() => {
                        first_text.get_or_insert(clock);
                    }
                    EngineEvent::Dictation(text) => {
                        first_text.get_or_insert(clock);
                        typed.push(text.clone());
                    }
                    _ => {}
                }
                if verbose && !matches!(event, EngineEvent::State(_) | EngineEvent::Partial(_)) {
                    lines.push(format!("    {clock:>7.0} мс  {event:?}"));
                }
            }
        }
        let calls = calls.borrow();
        let busy: f64 = calls.iter().map(|(_, ms)| ms).sum();
        let show = |v: Option<f64>| v.map_or("—".to_string(), |v| format!("{v:+.0}"));
        println!(
            "{name:<22} {:>9} {:>9} {:>10} {:>9.0} {:>10.0}%  {} вызовов, самый долгий {:.0} мс",
            show(signal),
            show(opened),
            show(first_text.and_then(|at| case.text_ms.first().map(|span| at - span[0]))),
            behind,
            busy / (audio.len() as f64 / 16.0) * 100.0,
            calls.len(),
            calls.iter().map(|(_, ms)| *ms).fold(0.0, f64::max),
        );
        println!("    текст: {}", typed.join(" | "));
        for line in lines {
            println!("{line}");
        }
    }
    println!("мс от конца команды (сигнал, диктовка) и от начала текста (1-е слово); «отстал» — худшее отставание воркера от звука");
    Ok(())
}
