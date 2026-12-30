//! Фоновый детектор wake-слова: акустическая сеть RKW2 (kws.rs, обучение —
//! tools/kws/train_multilang.py). Веса — resources/wake/river.bin (многоязычные) и
//! river-ru-en.bin (русский, украинский, болгарский, английский; есть живые записи
//! пользователя), по 117 КБ. Слушает эфир непрерывно и узнаёт сам звук «river / ривер»,
//! а не текст: десятые доли процента одного ядра и треть мегабайта памяти. Большая модель
//! распознаёт команду и подтверждает, что wake-слово было (engine.rs, `confirm_wake`):
//! ложное срабатывание детектора лишь будит её.
//!
//! Сеть одна срабатывает и на шум (сирена, лай, плач, дыхание), поэтому кандидат проходит
//! фильтры, не зависящие от языка (замеры — examples/wake_gate_probe.rs, docs/research/
//! wake-detector.md): слово заметно громче фона и всплеск уверенности не случайный.
//! Третий фильтр — речь ли это по Silero VAD — в engine.rs, где VAD уже работает.
//!
//! «Ривер» — начало обращения: перед словом нужна пауза (`PAUSE_FRAMES`). Срабатывания
//! посреди разговора, видео и песен (живая речь — главный источник ложных) отсекаются.
//!
//! Вторая ступень (`with_verifier`): сеть пошире, с окном 1,5 с вместо 0,73 с, слушает
//! кандидата целиком вместе с тем, что вокруг. Работает только на кандидатах — в покое ни
//! процессора, ни лишней памяти, кроме 1,6 с звука (100 КБ) и весов (~0,6 МБ).
//!
//! Русско-английский детектор — одна сеть с двумя головами, «ривер» и проверка
//! (river-ru-en-one.bin, RKW3): прежние три сети сложены в одну (`TcnModel::pack`) и дообучены
//! вместе (tools/kws/finetune_packed.py). Проверка считается всё время, зато звук для неё не
//! копится. Файла нет — работают прежние три (`available`).
//!
//! Детектор знает только «river»: свои wake-слова из настроек он не слышит (их по-прежнему
//! находит большая модель, пока она загружена).

use std::collections::VecDeque;
use std::path::{Path, PathBuf};

use crate::kws::{StreamingTcn, HOP_SAMPLES};
use crate::speech::WakeSpotter;

/// Веса детектора под включённые языки распознавания: у сети одних русского, украинского,
/// болгарского и английского «ривер» нет китайских «瑞沃 / 里沃» — по сути скольжения
/// гласных, из-за которых многоязычная сеть срабатывала на протяжное «и-а» и стон.
pub fn weights_for(languages: &[&str]) -> &'static str {
    const RU_EN: &[&str] = &["en", "ru", "uk", "bg"];
    if languages.iter().all(|language| RU_EN.contains(language)) {
        ONE_NET
    } else {
        MULTILINGUAL
    }
}

/// Одна сеть с двумя головами для русского, украинского, болгарского и английского.
pub const ONE_NET: &str = "wake/river-ru-en-one.bin";
/// Первая из трёх сетей, что работали до неё: запасной вариант, когда `ONE_NET` нет.
pub const RU_EN_FIRST: &str = "wake/river-ru-en.bin";
pub const MULTILINGUAL: &str = "wake/river.bin";
/// Все веса, для которых бывает личная подстройка.
pub const ALL_WEIGHTS: [&str; 3] = [ONE_NET, RU_EN_FIRST, MULTILINGUAL];

/// Веса, которые правда есть: `name`, для русско-английских без `ONE_NET` — прежние три сети,
/// иначе многоязычные. `resource` — путь к ресурсу по имени.
pub fn available(name: &'static str, resource: impl Fn(&str) -> PathBuf) -> (&'static str, PathBuf) {
    let spare = (name == ONE_NET).then_some(RU_EN_FIRST);
    [Some(name), spare]
        .into_iter()
        .flatten()
        .map(|name| (name, resource(name)))
        .find(|(_, path)| path.is_file())
        .unwrap_or_else(|| (MULTILINGUAL, resource(MULTILINGUAL)))
}

/// Детектор, как он работает в программе: сеть `weights` (общие веса `name` или личные,
/// сделанные из них) с порогами и помощниками этих весов. Второе — какие файлы взяты, для журнала.
pub fn assemble(
    name: &str,
    weights: &Path,
    resource: impl Fn(&str) -> PathBuf,
) -> anyhow::Result<(AcousticWakeSpotter, String)> {
    use crate::kws::TcnModel;
    let file = |name: &str| name.rsplit('/').next().unwrap_or(name).to_string();
    let model = TcnModel::load(weights)?;
    if model.has_check() {
        let mut spotter = AcousticWakeSpotter::from_model(model);
        spotter.set_verify_threshold(ONE_NET_VERIFY_THRESHOLD);
        return Ok((spotter, file(name)));
    }
    let helper = |helper: Option<&'static str>| {
        helper.map(|name| (name, resource(name))).filter(|(_, path)| path.is_file())
    };
    let (partner, verifier) = (helper(partner_for(name)), helper(verifier_for(name)));
    let spotter = match (&partner, &verifier) {
        // Все три складываются в одну сеть с двумя головами: признаки считаются один раз.
        (Some((_, partner)), Some((_, verifier))) => {
            let packed = TcnModel::pack(&[&model, &TcnModel::load(partner)?], &TcnModel::load(verifier)?)?;
            let mut spotter = AcousticWakeSpotter::from_model(packed);
            spotter.set_verify_threshold(ENSEMBLE_VERIFY_THRESHOLD);
            spotter
        }
        (None, Some((_, verifier))) => AcousticWakeSpotter::from_model(model).with_verifier(verifier)?,
        (Some((_, partner)), None) => {
            let mut spotter = AcousticWakeSpotter::from_model(model).with_partner(partner, 1.0)?;
            spotter.set_combine(Combine::Logit);
            spotter
        }
        (None, None) => AcousticWakeSpotter::from_model(model),
    };
    let names = [Some(file(name)), partner.map(|(p, _)| file(p)), verifier.map(|(v, _)| file(v))];
    Ok((spotter, names.into_iter().flatten().collect::<Vec<_>>().join(" + ")))
}

/// Личная подстройка весов `weights` (voice_adapt.rs): `<папка настроек>/wake/<имя>.personal.bin`
/// и рядом `.personal.json` — для каких весов (FNV-1a) и что показала подстройка.
pub fn personal_paths(config_dir: &Path, weights: &str) -> (std::path::PathBuf, std::path::PathBuf) {
    let stem = Path::new(weights).file_stem().and_then(|s| s.to_str()).unwrap_or("river");
    let dir = config_dir.join("wake");
    (dir.join(format!("{stem}.personal.bin")), dir.join(format!("{stem}.personal.json")))
}

/// Подстройка есть и сделана для этих весов: веса программы обновились — подстройка
/// старая, её признаки от других весов, и она молча не берётся.
pub fn personal_for(config_dir: &Path, weights: &str, base: &[u8]) -> Option<(std::path::PathBuf, serde_json::Value)> {
    let (bin, meta) = personal_paths(config_dir, weights);
    let meta: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(meta).ok()?).ok()?;
    let base = format!("{:016x}", crate::voice_adapt::fnv1a(base));
    let fits = meta.get("base").and_then(|v| v.as_str()) == Some(base.as_str());
    (fits && bin.is_file()).then_some((bin, meta))
}

/// Напарник весов `RU_EN_FIRST` в связке: вторая сеть слушает тот же звук, оценки сводятся
/// средним логитов, а вторая ступень берёт порог `ENSEMBLE_VERIFY_THRESHOLD`. Русско-английским
/// весам (ruen4) — многоязычные (ml7): обучены отдельно, ошибки у них разные. Замер 2026-11-04
/// (docs/research/wake-detector.md): пользователь 81 → 82 из 91, второй диктор 10 → 12 из 15,
/// ложных на шумах 11 → 10, на речи FLEURS 2 → 0.
pub fn partner_for(weights: &str) -> Option<&'static str> {
    (weights == RU_EN_FIRST).then_some(MULTILINGUAL)
}

/// Порог второй ступени в связке: сводная оценка первой уже строже, вторая только отсеивает явно
/// чужое.
pub const ENSEMBLE_VERIFY_THRESHOLD: f32 = 0.03;

/// Порог второй головы `ONE_NET` (замер 2026-12-30, docs/research/wake-detector.md): слов почти
/// не теряет, а ложных на разговоре меньше. Тихим словам — `QUIET_VERIFY_THRESHOLD`.
pub const ONE_NET_VERIFY_THRESHOLD: f32 = 0.38;

/// Вторая ступень к весам `RU_EN_FIRST`.
pub fn verifier_for(weights: &str) -> Option<&'static str> {
    (weights == RU_EN_FIRST).then_some("wake/verify-ru-en.bin")
}

/// Порог оценки сети. 0,9 — компромисс (docs/research/wake-detector.md): ~98 % «river» у
/// живых дикторов английского, 112/150 русского корпуса на голосах Windows, около 8 ложных
/// срабатываний в час сплошной живой речи. Выше порог — меньше ложных и больше пропусков.
pub const THRESHOLD: f32 = 0.9;
/// Всплеск короче трёх кадров (30 мс) засчитывается, только если сеть уверена хотя бы
/// на столько: короткие всплески — в основном шум и чужая речь.
pub const SHORT_RUN_PEAK: f32 = 0.95;
/// Насколько слово должно быть громче фона, дБ: у живых «river» 99 % выше 10 дБ.
pub const MIN_SNR_DB: f32 = 10.0;
/// После срабатывания — ждать, пока оценка не продержится ниже 0,6 порога 300 мс.
const RELEASE_FRAMES: usize = 30;
/// Громкость слова — пик за последние 700 мс, фон — 10-й перцентиль за 3 с.
const WORD_FRAMES: usize = 70;
const FLOOR_FRAMES: usize = 300;
/// Порог второй ступени: низкий — она отсеивает явно чужое (шумы, чужая речь), а «ривер»
/// пользователя почти не теряет (замеры — docs/research/wake-detector.md).
pub const VERIFY_THRESHOLD: f32 = 0.1;
/// Сколько звука до кандидата слышит вторая ступень, сэмплов (1,6 с).
const VERIFY_CONTEXT: usize = 25_600;
/// Её оценки за последние 200 мс до кандидата; не уверена — ждать ещё до 150 мс.
pub(crate) const VERIFY_LOOKBACK: usize = 20;
pub(crate) const VERIFY_WAIT_FRAMES: usize = 15;
/// Тихий кандидат (слово тише этого, дБ) проходит вторую ступень только с этой оценкой:
/// пользователь говорит в микрофон на −24…−30 дБ, ложные «из ничего» — на −44…−48 дБ.
const QUIET_WORD_DB: f32 = -38.0;
const QUIET_VERIFY_THRESHOLD: f32 = 0.5;
/// Пауза перед словом: столько кадров 10 мс тише `PAUSE_BELOW_WORD_DB` под громкостью
/// слова (и не меньше чем на 10 дБ выше фона), закончившаяся не дальше `PAUSE_SEARCH`
/// кадров до пика слова.
const PAUSE_FRAMES: usize = 25;
const PAUSE_BELOW_WORD_DB: f32 = 25.0;
const PAUSE_SEARCH: usize = 60;

pub struct AcousticWakeSpotter {
    kws: StreamingTcn,
    buffer: Vec<f32>,
    scores: Vec<f32>,
    /// Звук, ещё не сложившийся в кадр громкости.
    pending: Vec<f32>,
    /// Громкость кадров 10 мс, дБ от полной шкалы.
    levels: VecDeque<f32>,
    run: usize,
    peak: f32,
    fired: bool,
    quiet: usize,
    note: Option<String>,
    /// Последний кандидат отклонён только за то, что перед словом не было паузы.
    hint: bool,
    verifier: Option<StreamingTcn>,
    verify_threshold: f32,
    /// Вторая голова одной сети: оценки новых кадров и последние `VERIFY_LOOKBACK` из них.
    checks: Vec<f32>,
    recent_checks: VecDeque<f32>,
    /// Последние `VERIFY_CONTEXT` сэмплов — для второй ступени (только если она есть).
    history: VecDeque<f32>,
    /// Вторая ступень решает: кадров на ожидание, порог и описание кандидата до решения.
    verifying: Option<(usize, f32, String)>,
    pause_gate: bool,
    /// Ещё сети, слушающие тот же звук (связка): их оценки сводятся с оценкой `kws`.
    partners: Vec<StreamingTcn>,
    /// Доли сетей в сводной оценке: первая — `kws`, дальше — `partners` по порядку.
    shares: Vec<f32>,
    combine: Combine,
    partner_scores: Vec<f32>,
}

/// Как свести оценки нескольких сетей в одну.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Combine {
    /// Взвешенное среднее вероятностей.
    Mean,
    /// Взвешенное среднее логитов (уверенная сеть весит больше).
    Logit,
    /// Наименьшая: срабатывают только вместе.
    Min,
    /// Наибольшая: достаточно любой.
    Max,
}

impl Combine {
    pub fn parse(s: &str) -> Option<Self> {
        Some(match s {
            "mean" => Self::Mean,
            "logit" => Self::Logit,
            "min" => Self::Min,
            "max" => Self::Max,
            _ => return None,
        })
    }

    fn apply(self, scores: &[f32], shares: &[f32]) -> f32 {
        let total: f32 = shares.iter().sum::<f32>().max(1e-6);
        match self {
            Self::Mean => scores.iter().zip(shares).map(|(s, w)| s * w).sum::<f32>() / total,
            Self::Logit => {
                let z = scores
                    .iter()
                    .zip(shares)
                    .map(|(s, w)| {
                        let p = s.clamp(1e-6, 1.0 - 1e-6);
                        (p / (1.0 - p)).ln() * w
                    })
                    .sum::<f32>()
                    / total;
                1.0 / (1.0 + (-z).exp())
            }
            Self::Min => scores.iter().copied().fold(1.0, f32::min),
            Self::Max => scores.iter().copied().fold(0.0, f32::max),
        }
    }
}

impl AcousticWakeSpotter {
    /// Связка: ещё одна сеть RKW2 слушает тот же звук, `share` — её доля в сводной оценке
    /// (у первой сети доля 1, если не задано `set_shares`).
    pub fn with_partner(mut self, weights: &Path, share: f32) -> anyhow::Result<Self> {
        self.partners.push(StreamingTcn::from_path(weights, 0.99)?);
        if self.shares.is_empty() {
            self.shares.push(1.0);
        }
        self.shares.push(share);
        Ok(self)
    }

    /// Связка из готовой сети (например, с личной головой).
    pub fn with_partner_model(mut self, model: crate::kws::TcnModel, share: f32) -> Self {
        self.partners.push(StreamingTcn::new(model, 0.99));
        if self.shares.is_empty() {
            self.shares.push(1.0);
        }
        self.shares.push(share);
        self
    }

    /// Доля первой сети в связке.
    pub fn set_main_share(&mut self, share: f32) {
        if self.shares.is_empty() {
            self.shares.push(share);
        } else {
            self.shares[0] = share;
        }
    }

    pub fn set_combine(&mut self, combine: Combine) {
        self.combine = combine;
    }
    /// `weights` — файл RKW2 (resources/wake/river.bin).
    pub fn new(weights: &Path) -> anyhow::Result<Self> {
        Ok(Self::from_model(crate::kws::TcnModel::load(weights)?))
    }

    /// Детектор из готовой сети; у сети с двумя головами вторая — уже вторая ступень.
    pub fn from_model(model: crate::kws::TcnModel) -> Self {
        Self {
            // Срабатывания решает сам: StreamingTcn только считает оценки.
            kws: StreamingTcn::new(model, 0.99),
            buffer: Vec::new(),
            scores: Vec::new(),
            pending: Vec::with_capacity(HOP_SAMPLES),
            levels: VecDeque::with_capacity(FLOOR_FRAMES + 1),
            run: 0,
            peak: 0.0,
            fired: false,
            quiet: 0,
            note: None,
            hint: false,
            verifier: None,
            verify_threshold: VERIFY_THRESHOLD,
            checks: Vec::new(),
            recent_checks: VecDeque::with_capacity(VERIFY_LOOKBACK),
            history: VecDeque::new(),
            verifying: None,
            pause_gate: true,
            partners: Vec::new(),
            shares: Vec::new(),
            combine: Combine::Mean,
            partner_scores: Vec::new(),
        }
    }

    /// Вторая ступень — веса RKW2 (resources/wake/verify-*.bin).
    pub fn with_verifier(mut self, weights: &Path) -> anyhow::Result<Self> {
        self.verifier = Some(StreamingTcn::from_path(weights, 0.99)?);
        self.history = VecDeque::with_capacity(VERIFY_CONTEXT + 320);
        Ok(self)
    }

    /// Для замеров (examples/wake_gate_probe.rs): другой порог второй ступени.
    pub fn set_verify_threshold(&mut self, threshold: f32) {
        self.verify_threshold = threshold;
    }

    /// Для замеров: без проверки паузы перед словом.
    pub fn set_pause_gate(&mut self, on: bool) {
        self.pause_gate = on;
    }

    /// Решение второй ступени по новым оценкам: `Some(принят)` или `None` — ждать дальше.
    fn verify_scores(&mut self, scores: &[f32]) -> Option<bool> {
        let (left, threshold, note) = self.verifying.take()?;
        let best = scores.iter().copied().fold(0.0, f32::max);
        if best >= threshold {
            self.note = Some(format!("{note}, verifier {best:.2}"));
            return Some(true);
        }
        let left = left.saturating_sub(scores.len());
        if left == 0 {
            self.note = Some(format!("{note} - rejected: verifier {best:.2}"));
            return Some(false);
        }
        self.verifying = Some((left, threshold, note));
        None
    }

    fn push_levels(&mut self) {
        for &sample in &self.buffer {
            self.pending.push(sample);
            if self.pending.len() == HOP_SAMPLES {
                let energy = self.pending.iter().map(|x| x * x).sum::<f32>() / HOP_SAMPLES as f32;
                if self.levels.len() == FLOOR_FRAMES {
                    self.levels.pop_front();
                }
                self.levels.push_back(10.0 * energy.max(1e-12).log10());
                self.pending.clear();
            }
        }
    }

    /// Громкость слова и фона, дБ.
    fn loudness(&self) -> (f32, f32) {
        let word = self
            .levels
            .iter()
            .rev()
            .take(WORD_FRAMES)
            .copied()
            .fold(-120.0, f32::max);
        let mut all: Vec<f32> = self.levels.iter().copied().collect();
        if all.is_empty() {
            return (word, -120.0);
        }
        let nth = all.len() / 10;
        let (_, floor, _) = all.select_nth_unstable_by(nth, f32::total_cmp);
        (word, *floor)
    }

    /// Была ли пауза перед словом: идём назад от пика громкости за последние 700 мс.
    /// Кадры до начала истории (сразу после запуска) считаются тишиной.
    fn paused_before(&self, word: f32, floor: f32) -> bool {
        let quiet = (word - PAUSE_BELOW_WORD_DB).max(floor + MIN_SNR_DB);
        let newest = self.levels.len();
        let peak = (newest.saturating_sub(WORD_FRAMES)..newest)
            .max_by(|&a, &b| self.levels[a].total_cmp(&self.levels[b]))
            .unwrap_or(newest);
        let mut run = 0;
        for back in 1..=PAUSE_SEARCH + PAUSE_FRAMES {
            let level = peak.checked_sub(back).map_or(-120.0, |i| self.levels[i]);
            run = if level < quiet { run + 1 } else { 0 };
            if run >= PAUSE_FRAMES {
                return true;
            }
        }
        false
    }

    /// Кандидат: оценка выше порога, всплеск не случайный. Возвращает, принят ли он.
    fn judge(&mut self) -> bool {
        let (word, floor) = self.loudness();
        let snr = word - floor;
        self.hint = false;
        let verdict = if snr < MIN_SNR_DB {
            Some(format!("rejected: only {snr:+.0} dB over the background"))
        } else if self.pause_gate && !self.paused_before(word, floor) {
            self.hint = true;
            Some("rejected: no pause before the word".to_string())
        } else {
            None
        };
        self.note = Some(format!(
            "score {:.2}, {} frames, level {word:.0} dB, background {floor:.0} dB ({snr:+.0}){}",
            self.peak,
            self.run,
            verdict.as_ref().map(|v| format!(" - {v}")).unwrap_or_default()
        ));
        verdict.is_none()
    }
}

impl WakeSpotter for AcousticWakeSpotter {
    fn feed(&mut self, pcm: &[i16]) -> bool {
        // Кусками по 20 мс: громкость слова берётся там, где сработала сеть, даже когда
        // после загрузки моделей приходит сразу несколько секунд звука.
        let mut spotted = false;
        for piece in pcm.chunks(320) {
            spotted |= self.feed_piece(piece);
        }
        spotted
    }

    fn reset(&mut self) {
        self.kws.reset();
        for partner in &mut self.partners {
            partner.reset();
        }
        self.history.clear();
        self.recent_checks.clear();
        self.verifying = None;
        self.run = 0;
        self.peak = 0.0;
        self.fired = false;
        self.quiet = 0;
    }

    fn set_wake_words(&mut self, _wake_words: &[String]) {}

    fn take_note(&mut self) -> Option<String> {
        self.note.take()
    }

    fn take_hint(&mut self) -> bool {
        std::mem::take(&mut self.hint)
    }
}

impl AcousticWakeSpotter {
    /// Кандидат прошёл фильтры: без второй ступени принят, с ней — её слово.
    fn second_opinion(&mut self) -> bool {
        let scores: Vec<f32> = if let Some(verifier) = self.verifier.as_mut() {
            verifier.reset();
            let context: Vec<f32> = self.history.iter().copied().collect();
            let mut scores = Vec::new();
            verifier.feed_scores(&context, &mut scores);
            scores
        } else if self.kws.has_check() {
            self.recent_checks.iter().copied().collect()
        } else {
            return true;
        };
        let recent = scores.len().saturating_sub(VERIFY_LOOKBACK);
        let note = self.note.take().unwrap_or_default();
        let (word, _) = self.loudness();
        let threshold = if word < QUIET_WORD_DB {
            self.verify_threshold.max(QUIET_VERIFY_THRESHOLD)
        } else {
            self.verify_threshold
        };
        // Оценки до кандидата не тратят ожидание после него.
        self.verifying = Some((VERIFY_WAIT_FRAMES + scores.len() - recent, threshold, note));
        self.verify_scores(&scores[recent..]) == Some(true)
    }

    fn feed_piece(&mut self, pcm: &[i16]) -> bool {
        self.buffer.clear();
        self.buffer
            .extend(pcm.iter().map(|sample| *sample as f32 / 32_768.0));
        self.push_levels();
        let mut spotted = false;
        if let Some(verifier) = self.verifier.as_mut() {
            let overflow = (self.history.len() + self.buffer.len()).saturating_sub(VERIFY_CONTEXT);
            self.history.drain(..overflow.min(self.history.len()));
            self.history.extend(self.buffer.iter().copied());
            if self.verifying.is_some() {
                self.scores.clear();
                verifier.feed_scores(&self.buffer, &mut self.scores);
                let scores = std::mem::take(&mut self.scores);
                spotted |= self.verify_scores(&scores) == Some(true);
                self.scores = scores;
            }
        }
        self.scores.clear();
        self.checks.clear();
        self.kws.feed_both(&self.buffer, &mut self.scores, &mut self.checks);
        if self.verifier.is_none() && !self.checks.is_empty() {
            let checks = std::mem::take(&mut self.checks);
            if self.verifying.is_some() {
                spotted |= self.verify_scores(&checks) == Some(true);
            }
            self.recent_checks.extend(&checks);
            let old = self.recent_checks.len().saturating_sub(VERIFY_LOOKBACK);
            self.recent_checks.drain(..old);
            self.checks = checks;
        }
        if !self.partners.is_empty() {
            // Все сети с одним входом и шагом: кадров у каждой столько же.
            let n = self.partners.len() + 1;
            let mut all = vec![0.0f32; self.scores.len() * n];
            for (i, s) in self.scores.iter().enumerate() {
                all[i * n] = *s;
            }
            for (k, partner) in self.partners.iter_mut().enumerate() {
                self.partner_scores.clear();
                partner.feed_scores(&self.buffer, &mut self.partner_scores);
                for (i, s) in self.partner_scores.iter().take(self.scores.len()).enumerate() {
                    all[i * n + k + 1] = *s;
                }
            }
            for i in 0..self.scores.len() {
                self.scores[i] = self.combine.apply(&all[i * n..(i + 1) * n], &self.shares);
            }
        }
        for i in 0..self.scores.len() {
            let score = self.scores[i];
            if self.fired {
                self.quiet = if score < THRESHOLD * 0.6 { self.quiet + 1 } else { 0 };
                if self.quiet >= RELEASE_FRAMES {
                    self.fired = false;
                    self.quiet = 0;
                }
                continue;
            }
            if score >= THRESHOLD {
                self.run += 1;
                self.peak = self.peak.max(score);
            } else {
                self.run = 0;
                self.peak = 0.0;
            }
            if self.run >= 3 || (self.run == 2 && self.peak >= SHORT_RUN_PEAK) {
                // Срабатывание решено: дальше этот всплеск не рассматривается, как бы он
                // ни кончился, — повторное только после затишья.
                self.fired = true;
                if self.judge() {
                    spotted |= self.second_opinion();
                }
                self.run = 0;
                self.peak = 0.0;
            }
        }
        spotted
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn resource(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("resources").join(name)
    }

    #[test]
    fn russian_and_english_use_one_network_and_fall_back_to_the_three() {
        let name = weights_for(&["en", "ru"]);
        assert_eq!(name, ONE_NET);
        assert_eq!(weights_for(&["en", "de"]), MULTILINGUAL);
        let (found, path) = available(name, resource);
        assert_eq!(found, ONE_NET);
        let (spotter, files) = assemble(found, &path, resource).unwrap();
        assert_eq!(files, "river-ru-en-one.bin");
        assert_eq!(spotter.verify_threshold, ONE_NET_VERIFY_THRESHOLD);

        let missing = PathBuf::from("no such file");
        let without = |name: &str| if name == ONE_NET { missing.clone() } else { resource(name) };
        let (found, path) = available(name, without);
        assert_eq!(found, RU_EN_FIRST);
        let (spotter, files) = assemble(found, &path, without).unwrap();
        assert_eq!(files, "river-ru-en.bin + river.bin + verify-ru-en.bin");
        assert_eq!(spotter.verify_threshold, ENSEMBLE_VERIFY_THRESHOLD);

        let last = |name: &str| if name == MULTILINGUAL { resource(name) } else { missing.clone() };
        assert_eq!(available(name, last).0, MULTILINGUAL);
        assert_eq!(assemble(MULTILINGUAL, &resource(MULTILINGUAL), resource).unwrap().1, "river.bin");
    }

    /// Банк чужой речи собран под веса рядом: иначе подстройка под голос не запустится.
    #[test]
    fn every_shipped_network_has_its_bank() {
        for name in ALL_WEIGHTS {
            let bytes = std::fs::read(resource(name)).unwrap();
            crate::voice_adapt::Bank::load(&resource(name).with_extension("bank"), &bytes).unwrap();
        }
    }

    #[test]
    fn combine_scores() {
        let shares = [1.0, 1.0];
        assert!((Combine::Mean.apply(&[0.9, 0.5], &shares) - 0.7).abs() < 1e-6);
        assert_eq!(Combine::Min.apply(&[0.9, 0.5], &shares), 0.5);
        assert_eq!(Combine::Max.apply(&[0.9, 0.5], &shares), 0.9);
        // равные логиты разного знака — середина; уверенная сеть перевешивает в среднем логитов
        assert!((Combine::Logit.apply(&[0.9, 0.1], &shares) - 0.5).abs() < 1e-4);
        assert!(Combine::Logit.apply(&[0.999, 0.4], &shares) > Combine::Mean.apply(&[0.999, 0.4], &shares));
        assert_eq!(Combine::parse("logit"), Some(Combine::Logit));
        assert_eq!(Combine::parse("x"), None);
    }
}
