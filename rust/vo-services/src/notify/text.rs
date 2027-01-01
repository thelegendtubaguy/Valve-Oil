//! A notification's words, in the VO screen's language. Phrases the VO screen already has come from its catalog, so
//! both word a pause alike.

use serde_json::Value;
use vo_screen::data::format::{display_name, duration};
use vo_screen::data::i18n::Language;

use super::watch::{Event, What};

/// The longest reason of Klipper's put in a message.
const REASON_CHARS: usize = 200;

/// The kinds of event a destination picks, by the names Valve Oil UI and the destinations file use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Attention,
    QueueRunout,
    Finished,
    Failed,
    Started,
    Cancelled,
    Resumed,
}

impl Kind {
    pub const ALL: [Kind; 7] = [
        Kind::Attention,
        Kind::QueueRunout,
        Kind::Finished,
        Kind::Failed,
        Kind::Started,
        Kind::Cancelled,
        Kind::Resumed,
    ];

    pub fn id(self) -> &'static str {
        match self {
            Kind::Attention => "attention",
            Kind::QueueRunout => "queue_runout",
            Kind::Finished => "finished",
            Kind::Failed => "failed",
            Kind::Started => "started",
            Kind::Cancelled => "cancelled",
            Kind::Resumed => "resumed",
        }
    }

    pub fn parse(id: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|kind| kind.id() == id)
    }

    pub fn of(what: &What) -> Kind {
        match what {
            What::Started => Kind::Started,
            What::Attention { .. } => Kind::Attention,
            What::Resumed => Kind::Resumed,
            What::Finished => Kind::Finished,
            What::Cancelled => Kind::Cancelled,
            What::QueueRunout { .. } => Kind::QueueRunout,
            What::Interrupted | What::Slipped | What::Error { .. } | What::Stopped { .. } => Kind::Failed,
        }
    }

    /// Apprise's type, which picks the message's color or icon where a service shows one.
    pub fn apprise(self) -> &'static str {
        match self {
            Kind::Attention | Kind::QueueRunout => "warning",
            Kind::Finished => "success",
            Kind::Failed => "failure",
            Kind::Started | Kind::Cancelled | Kind::Resumed => "info",
        }
    }
}

/// How the printer is named and which language it speaks, as the operator set them.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Voice {
    pub language: Language,
    /// Empty when the printer has no name.
    pub printer: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Text {
    pub title: String,
    pub body: String,
}

impl Voice {
    fn titled(&self, title: &str, body: String) -> Text {
        let title = if self.printer.is_empty() {
            title.to_string()
        } else {
            format!("{} · {title}", self.printer)
        };
        // Some services refuse a message without a body.
        let body = if body.is_empty() { title.clone() } else { body };
        Text { title, body }
    }

    /// `event` in words, with how long a finished print took when that is known, and for a print that ended the file of
    /// the queued one that waits for the plate.
    pub fn event(&self, event: &Event, took: Option<f64>, next: Option<&str>) -> Text {
        let language = self.language;
        let file = if event.file.is_empty() {
            String::new()
        } else {
            display_name(&event.file)
        };
        let lines = |rest: &[&str]| {
            let parts = std::iter::once(file.as_str()).chain(rest.iter().copied());
            parts.filter(|part| !part.is_empty()).collect::<Vec<_>>().join("\n")
        };
        let next = next
            .map(|next| say(language, NEXT).replace("{}", &display_name(next)))
            .unwrap_or_default();
        let ended = |rest: &str| lines(&[rest, &next]);
        let (title, body) = match &event.what {
            What::Started => (say(language, STARTED), file.clone()),
            What::Resumed => (say(language, RESUMED), file.clone()),
            What::Finished => {
                let took = took.map(|seconds| duration(seconds, language)).unwrap_or_default();
                (say(language, FINISHED), ended(&took))
            }
            What::Cancelled => (say(language, CANCELLED), ended("")),
            What::Interrupted => (say(language, FAILED), ended(say(language, INTERRUPTED))),
            What::Slipped => (say(language, FAILED), ended(language.text("A motor slipped"))),
            What::Error { message } => (say(language, FAILED), ended(&reason(message))),
            What::Stopped { message } => (language.text("Klipper stopped"), lines(&[&reason(message)])),
            What::QueueRunout { filament } => {
                let ran_out = say(language, RAN_OUT).replace("{}", filament);
                let ran_out = if filament.is_empty() { "" } else { &ran_out };
                let load = say(language, QUEUE_RUNOUT_BODY);
                (say(language, QUEUE_RUNOUT), lines(&[ran_out, load]))
            }
            What::Attention {
                reason,
                error: Some(error),
                ..
            } if reason == "z_offset" => {
                let (title, rest) = pause(language, reason);
                (title, lines(&[error, rest]))
            }
            What::Attention { error: Some(error), .. } => (language.text("The QIDI Box stopped"), lines(&[error])),
            What::Attention { reason, .. } => {
                let (title, rest) = pause(language, reason);
                (title, lines(&[rest]))
            }
        };
        self.titled(title, body)
    }

    /// Why `event` needs the operator, for the page of a paired printer, which says itself what happened and where.
    pub fn why(&self, event: &Event) -> String {
        let language = self.language;
        let said = match &event.what {
            What::Attention { error: Some(error), .. } => error.clone(),
            What::Attention { reason, .. } => pause(language, reason).0.to_string(),
            What::Interrupted => say(language, INTERRUPTED).to_string(),
            What::Slipped => language.text("A motor slipped").to_string(),
            What::Error { message } | What::Stopped { message } => reason(message),
            _ => String::new(),
        };
        if said.is_empty() && !event.file.is_empty() {
            display_name(&event.file)
        } else {
            said
        }
    }

    pub fn test(&self) -> Text {
        self.titled(say(self.language, TEST), say(self.language, TEST_BODY).to_string())
    }
}

/// Why the print waits and what to do, as Home's pause card says it. A runout, a tangle, a tool with no slot, and the
/// start's spool question have a screen of their own there, so their words are from here.
fn pause(language: Language, reason: &str) -> (&str, &str) {
    match reason {
        "spool_choice" | "no_slot" => (say(language, SPOOL_CHOICE), say(language, SPOOL_CHOICE_BODY)),
        "tangled" => (say(language, TANGLED), say(language, TANGLED_BODY)),
        "box_runout" => (say(language, BOX_RUNOUT), say(language, BOX_RUNOUT_BODY)),
        "external_runout" => (
            language.text("The external spool ran out"),
            language.text("Its filament ran out at the toolhead. Load the external spool, then resume."),
        ),
        "reload_failed" => (
            language.text("The Box couldn't reload"),
            language.text(
                "A Box slot ran out and the automatic reload didn't load another slot. Load a spool, then resume.",
            ),
        ),
        "box_step" => (language.text("The QIDI Box stopped"), say(language, BOX_STEP_BODY)),
        "box_buffer" => (
            language.text("The Box isn't feeding filament"),
            language.text("Its buffer hasn't asked for filament, so the nozzle has likely run dry. The buffer is the spring-loaded part after the Box's hub, where the slots' tubes join. Tight filament pulls it to the end of its travel, and the Box should push more there. If it's at that end now, its switch or wiring has failed, so cancel and print from the external spool until it's fixed. If it's stuck anywhere else, free it, check that the tubes are pushed all the way in, and resume."),
        ),
        "step_loss" => (
            language.text("A motor slipped"),
            language.text("The toolhead may be off position. Resume homes X and Y first."),
        ),
        "z_offset" => (
            language.text("The Z offset couldn't be measured"),
            language.text(
                "Resume prints with your saved Z offset, so check it first. To measure again, cancel and start over.",
            ),
        ),
        _ => (
            language.text("The print paused itself"),
            language.text("The print file or a macro paused it, as for a filament change. Resume when you're ready."),
        ),
    }
}

/// Klipper's reason: the first line of its message, which for QIDI's errors is JSON with the text in `msg`.
fn reason(message: &str) -> String {
    let parsed = serde_json::from_str::<Value>(message).ok();
    let said = parsed
        .as_ref()
        .and_then(|value| value.get("msg").or_else(|| value.get("message")))
        .and_then(Value::as_str)
        .unwrap_or(message);
    let line = said.lines().map(str::trim).find(|line| !line.is_empty()).unwrap_or("");
    line.chars().take(REASON_CHARS).collect()
}

/// English, Russian, Hungarian, Chinese, Japanese, French.
type Words = [&'static str; 6];

fn say(language: Language, words: Words) -> &'static str {
    match language {
        Language::English => words[0],
        Language::Russian => words[1],
        Language::Hungarian => words[2],
        Language::Chinese => words[3],
        Language::Japanese => words[4],
        Language::French => words[5],
    }
}

const STARTED: Words = [
    "Print started",
    "Печать началась",
    "A nyomtatás elindult",
    "打印已开始",
    "印刷を開始しました",
    "Impression commencée",
];
const RESUMED: Words = [
    "Print resumed",
    "Печать продолжается",
    "A nyomtatás folytatódik",
    "打印已继续",
    "印刷を再開しました",
    "Impression reprise",
];
const FINISHED: Words = [
    "Print finished",
    "Печать завершена",
    "A nyomtatás elkészült",
    "打印已完成",
    "印刷が完了しました",
    "Impression terminée",
];
const CANCELLED: Words = [
    "Print cancelled",
    "Печать отменена",
    "Nyomtatás megszakítva",
    "打印已取消",
    "印刷がキャンセルされました",
    "Impression annulée",
];
const FAILED: Words = [
    "Print failed",
    "Печать прервана из-за ошибки",
    "A nyomtatás hibával leállt",
    "打印失败",
    "印刷に失敗しました",
    "Échec de l’impression",
];
const INTERRUPTED: Words = [
    "The printer or Klipper restarted before it finished.",
    "Принтер или Klipper перезапустился до её завершения.",
    "A nyomtató vagy a Klipper újraindult, mielőtt elkészült volna.",
    "打印完成前，打印机或 Klipper 重新启动了。",
    "完了する前にプリンターまたは Klipper が再起動しました。",
    "L’imprimante ou Klipper a redémarré avant la fin.",
];
const SPOOL_CHOICE: Words = [
    "The print is waiting for a spool",
    "Печать ждёт выбора катушки",
    "A nyomtatás tekercsre vár",
    "打印正在等待选择料盘",
    "印刷がスプールの選択を待っています",
    "L’impression attend une bobine",
];
const SPOOL_CHOICE_BODY: Words = [
    "Choose which spool it prints from.",
    "Выберите катушку для печати.",
    "Válaszd ki, melyik tekercsről nyomtasson.",
    "请选择用哪个料盘打印。",
    "どのスプールで印刷するかを選んでください。",
    "Choisissez la bobine à utiliser.",
];
const TANGLED: Words = [
    "The spool is tangled",
    "Катушка запуталась",
    "Összegabalyodott a tekercs",
    "料盘缠料",
    "スプールが絡まっています",
    "La bobine est emmêlée",
];
const TANGLED_BODY: Words = [
    "Untangle it, or continue from another spool.",
    "Распутайте её или продолжите с другой катушки.",
    "Bogozd ki, vagy folytasd egy másik tekercsről.",
    "请解开缠料，或用其他料盘继续。",
    "絡まりをほどくか、別のスプールで続けてください。",
    "Démêlez-la ou continuez avec une autre bobine.",
];
const BOX_RUNOUT: Words = [
    "A Box slot ran out",
    "В слоте Box закончился филамент",
    "Kifogyott egy Box rekesz",
    "Box 料槽已用尽",
    "Box スロットのフィラメントが切れました",
    "Un emplacement de la Box est vide",
];
const BOX_RUNOUT_BODY: Words = [
    "Load a spool, or continue from another one.",
    "Загрузите катушку или продолжите с другой.",
    "Tölts be egy tekercset, vagy folytasd egy másikról.",
    "请装入料盘，或用其他料盘继续。",
    "スプールを装填するか、別のスプールで続けてください。",
    "Chargez une bobine ou continuez avec une autre.",
];
const BOX_STEP_BODY: Words = [
    "Fix it on the Box card, then resume.",
    "Устраните проблему на карточке Box и продолжите печать.",
    "Javítsd a Box kártyán, majd folytasd.",
    "请在 Box 卡上处理，然后继续。",
    "Box カードで対処してから再開してください。",
    "Corrigez-le depuis la carte de la Box, puis reprenez.",
];
const NEXT: Words = [
    "Next is {}, once the build plate is clear.",
    "Далее {}, как только стол освободится.",
    "Ezután {} következik, amint üres az asztal.",
    "热床清空后，下一个打印是 {}。",
    "プレートが空になったら、次は {} です。",
    "Ensuite {}, dès que le plateau est vide.",
];
const QUEUE_RUNOUT: Words = [
    "A queued print needs a spool",
    "Для печати в очереди нужна катушка",
    "Egy sorban álló nyomtatáshoz tekercs kell",
    "队列中的打印需要料盘",
    "キュー内の印刷にスプールが必要です",
    "Une impression de la file a besoin d’une bobine",
];
/// Takes the filament's name.
const RAN_OUT: Words = [
    "{} ran out.",
    "Филамент {} закончился.",
    "Elfogyott a filament ({}).",
    "{} 已用尽。",
    "{} がなくなりました。",
    "La bobine de {} est vide.",
];
const QUEUE_RUNOUT_BODY: Words = [
    "Load the same filament again, or choose another slot for this print.",
    "Загрузите такой же филамент или выберите для этой печати другой слот.",
    "Tölts be ugyanilyen filamentet, vagy válassz másik Box-helyet ehhez a nyomtatáshoz.",
    "请装入相同的耗材，或为此打印选择其他槽位。",
    "同じフィラメントを装填するか、この印刷に別のスロットを選んでください。",
    "Chargez le même filament ou choisissez un autre emplacement pour cette impression.",
];
const TEST: Words = [
    "Test notification",
    "Пробное уведомление",
    "Tesztértesítés",
    "测试通知",
    "テスト通知",
    "Notification de test",
];
const TEST_BODY: Words = [
    "Notifications from this printer arrive here.",
    "Уведомления от этого принтера приходят сюда.",
    "A nyomtató értesítései ide érkeznek.",
    "此打印机的通知会发送到这里。",
    "このプリンターの通知はここに届きます。",
    "Les notifications de cette imprimante arrivent ici.",
];

#[cfg(test)]
mod tests {
    use super::*;

    const LANGUAGES: [Language; 6] = [
        Language::English,
        Language::Russian,
        Language::Hungarian,
        Language::Chinese,
        Language::Japanese,
        Language::French,
    ];

    fn event(what: What) -> Event {
        Event {
            what,
            file: "parts/cube.gcode".into(),
        }
    }

    #[test]
    fn a_message_names_the_printer_the_print_and_why() {
        let voice = Voice {
            language: Language::English,
            printer: "Garage Max".into(),
        };
        let finished = voice.event(&event(What::Finished), Some(4980.0), None);
        assert_eq!(finished.title, "Garage Max · Print finished");
        assert_eq!(finished.body, "cube\n1 h 23 m");
        let stopped = voice.event(
            &Event {
                what: What::Stopped {
                    message: "MCU 'mcu' shutdown: Timer too close\nThis often indicates the host is overloaded.".into(),
                },
                file: String::new(),
            },
            None,
            None,
        );
        assert_eq!(stopped.title, "Garage Max · Klipper stopped");
        assert_eq!(stopped.body, "MCU 'mcu' shutdown: Timer too close");
        let failed = Voice::default().event(
            &event(What::Error {
                message: r#"{"code":"key111", "msg":"Move out of range", "values":[]}"#.into(),
            }),
            None,
            None,
        );
        assert_eq!(failed.title, "Print failed");
        assert_eq!(failed.body, "cube\nMove out of range");
        let paused = Voice::default().event(
            &event(What::Attention {
                reason: "paused_by_print".into(),
                since: 0.0,
                error: Some("Slot 1A is empty. (QDE_004_017)".into()),
            }),
            None,
            None,
        );
        assert_eq!(paused.title, "The QIDI Box stopped");
        assert_eq!(paused.body, "cube\nSlot 1A is empty. (QDE_004_017)");
        let unmeasured = Voice::default().event(
            &event(What::Attention {
                reason: "z_offset".into(),
                since: 0.0,
                error: Some("The test line is uneven.".into()),
            }),
            None,
            None,
        );
        assert_eq!(unmeasured.title, "The Z offset couldn't be measured");
        assert!(
            unmeasured
                .body
                .starts_with("cube\nThe test line is uneven.\nResume prints"),
            "{}",
            unmeasured.body
        );
    }

    #[test]
    fn every_pause_reason_is_worded_in_every_language() {
        // Each reason `_reason` in installer/klipper/extras/load_alert.py gives.
        let source = include_str!("../../../../installer/klipper/extras/load_alert.py");
        let reasons = [
            "spool_choice",
            "no_slot",
            "tangled",
            "box_runout",
            "external_runout",
            "reload_failed",
            "box_step",
            "box_buffer",
            "step_loss",
            "z_offset",
            "paused_by_print",
        ];
        for reason in reasons {
            assert!(source.contains(&format!("\"{reason}\"")), "{reason}");
            let english = pause(Language::English, reason);
            for language in &LANGUAGES[1..] {
                let words = pause(*language, reason);
                assert_ne!(words.0, english.0, "{reason} {language:?}");
                assert_ne!(words.1, english.1, "{reason} {language:?}");
            }
        }
        for language in &LANGUAGES[1..] {
            for phrase in ["Klipper stopped", "A motor slipped"] {
                assert_ne!(language.text(phrase), phrase, "{language:?}");
            }
        }
    }

    #[test]
    fn a_message_always_has_a_body() {
        for language in LANGUAGES {
            let voice = Voice {
                language,
                printer: String::new(),
            };
            let stopped = Event {
                what: What::Stopped { message: String::new() },
                file: String::new(),
            };
            assert!(!voice.event(&stopped, None, None).body.is_empty());
        }
    }

    #[test]
    fn the_message_that_a_print_ended_names_the_next_one() {
        let next = Some("clips/cable_clip.gcode.3mf");
        let body = |what: What, took| Voice::default().event(&event(what), took, next).body;
        let line = "Next is cable_clip, once the build plate is clear.";
        assert_eq!(body(What::Finished, Some(4980.0)), format!("cube\n1 h 23 m\n{line}"));
        assert_eq!(body(What::Finished, None), format!("cube\n{line}"));
        assert_eq!(body(What::Cancelled, None), format!("cube\n{line}"));
        assert_eq!(body(What::Slipped, None), format!("cube\nA motor slipped\n{line}"));
        for what in [What::Started, What::Resumed] {
            assert_eq!(body(what, None), "cube");
        }
        let stopped = What::Stopped {
            message: "Timer too close".into(),
        };
        assert_eq!(body(stopped, None), "cube\nTimer too close");
    }

    #[test]
    fn a_queued_print_without_its_spool_is_named_with_the_filament_in_every_language() {
        let words = |language, filament: &str| {
            let voice = Voice {
                language,
                printer: String::new(),
            };
            let what = What::QueueRunout {
                filament: filament.into(),
            };
            voice.event(&event(what), None, Some("next.gcode"))
        };
        let english = words(Language::English, "QIDI PLA Basic");
        assert_eq!(english.title, "A queued print needs a spool");
        assert_eq!(
            english.body,
            "cube\nQIDI PLA Basic ran out.\nLoad the same filament again, or choose another slot for this print."
        );
        for language in LANGUAGES {
            let text = words(language, "QIDI PLA Basic");
            assert!(
                text.body.starts_with("cube\n") && text.body.contains("QIDI PLA Basic"),
                "{language:?}"
            );
            assert_eq!(words(language, "").body.lines().count(), 2, "{language:?}");
            for phrase in [NEXT, RAN_OUT] {
                assert_eq!(say(language, phrase).matches("{}").count(), 1, "{language:?}");
            }
            for phrase in [NEXT, QUEUE_RUNOUT, RAN_OUT, QUEUE_RUNOUT_BODY] {
                assert!(
                    language == Language::English || say(language, phrase) != phrase[0],
                    "{language:?}"
                );
            }
        }
    }
}
