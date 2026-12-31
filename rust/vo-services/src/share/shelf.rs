//! What owns a kind whose items are a small list somewhere else ([`Home`]): it keeps the [`List`] beside it in a file
//! only the printer's user reads, and answers vo-peers' calls.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

use serde_json::{json, Value};
use vo_common::{clock, files, jobs};

use super::list::{self, Entry, List, Rules, Settled};
use super::{group, news, verdict, Answer, Ask, Change, Group, Log, Owner, Refused, Verdict};

const LIMIT: u64 = 4 * 1024 * 1024;
/// Between looks at whether what changes wait for is over, in seconds.
const RETRY: f64 = 30.0;

/// Where the list is.
pub trait Home: Send + Sync + 'static {
    const KIND: &'static str;
    /// The most items it holds.
    const MOST: usize;

    /// The list as it is, and whether it was put back from an earlier copy. None while it can't be read.
    fn read(&self, list: &mut List) -> Option<(Vec<Entry>, bool)>;

    /// The list holds something else now, or will once it replaces what is `there`. Note it in what `list` keeps for
    /// this home.
    fn changed(&self, _list: &mut List, _there: Option<&[Entry]>) {}

    /// After `list` was saved. It is saved again when this changes it.
    fn saved(&self, _list: &mut List) {}

    /// Whether the printer says now what fits it.
    fn ready(&self) -> bool {
        true
    }

    /// Whether this printer can have an item, by what it last said.
    fn fits(&self, value: &Value) -> bool;

    /// Whether two look like the same one to the operator.
    fn alike(&self, one: &Value, other: &Value) -> bool;

    /// Put `settled` in place of `now`, and answer whether that was done. It isn't when the list changed meanwhile.
    fn replace(&self, now: &[Entry], settled: &Settled) -> Result<bool, String>;

    /// An item as both UIs read it, without a secret.
    fn shown(&self, entry: &Entry) -> Value;
}

struct Inner<H> {
    home: H,
    path: PathBuf,
    log: Log,
    list: Mutex<List>,
    /// Whether a thread looks for the end of what changes wait for.
    retrying: AtomicBool,
}

pub struct Shelf<H>(Arc<Inner<H>>);

/// The list as saved at `path`, None when there is none or it can't be read.
pub fn read(path: &Path) -> Option<List> {
    jobs::read_json(path, LIMIT).map(|saved| List::parse(&saved))
}

impl<H: Home> Shelf<H> {
    pub fn new(home: H, path: PathBuf) -> Shelf<H> {
        Shelf(Arc::new(Inner {
            home,
            list: Mutex::new(read(&path).unwrap_or_default()),
            path,
            log: Log::default(),
            retrying: AtomicBool::new(false),
        }))
    }

    /// Take a page of changes as printers send it. One that can't be right is left out.
    pub fn take_sent(&self, from: &str, changes: &Value) -> Answer {
        let changes: Vec<Change> = changes
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Change::parse)
            .collect();
        self.take(from, &changes)
    }

    /// Take the operator's `{"answers": [...]}`.
    pub fn answer_sent(&self, body: &Value) -> Answer {
        let answers = body["answers"].as_array();
        let answers: Option<Vec<_>> = answers.and_then(|answers| answers.iter().map(verdict).collect());
        self.answer(&answers.ok_or_else(|| Refused(400, "The call can't be read.".into()))?)
    }

    /// Look at the list, and put the others' changes in it when that can be done now.
    fn round(&self) -> Result<Round<'_, H>, Refused> {
        let mut round = Round::begin(&self.0)?;
        round.notice()?;
        round.take_over()?;
        if round.waiting() > 0 && !self.0.retrying.swap(true, Ordering::Relaxed) {
            let inner = Arc::clone(&self.0);
            let retry = move || Shelf(inner).retry();
            if std::thread::Builder::new().name("share".into()).spawn(retry).is_err() {
                self.0.retrying.store(false, Ordering::Relaxed);
            }
        }
        Ok(round)
    }

    /// Look again until nothing waits.
    fn retry(&self) {
        loop {
            std::thread::sleep(clock::seconds(RETRY));
            let waits = group().shares(H::KIND)
                && Round::begin(&self.0).is_ok_and(|mut round| {
                    let before = round.waiting();
                    let tried = round.notice().and_then(|()| round.take_over());
                    if before > 0 && round.waiting() == 0 {
                        news(H::KIND);
                    }
                    tried.is_err() || round.waiting() > 0
                });
            if !waits {
                return self.0.retrying.store(false, Ordering::Relaxed);
            }
        }
    }
}

/// One look at the list, with nothing else changing what is shared.
struct Round<'a, H> {
    inner: &'a Inner<H>,
    group: Group,
    list: MutexGuard<'a, List>,
    /// What the file holds.
    saved: List,
    /// The list as it is.
    now: Vec<Entry>,
    /// Whether that was read, rather than as it was last known.
    read: bool,
    put_back: bool,
    settled: Settled,
}

impl<'a, H: Home> Round<'a, H> {
    fn begin(inner: &'a Inner<H>) -> Result<Round<'a, H>, Refused> {
        let group = group();
        if group.me.is_empty() {
            return Err(Refused(503, "This printer isn't paired.".into()));
        }
        let mut list = inner.list.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let saved = list.clone();
        let (now, put_back, read) = match inner.home.read(&mut list) {
            Some((now, put_back)) => (now, put_back, true),
            None => (list.last(), false, false),
        };
        let mut round = Round {
            inner,
            group,
            list,
            saved,
            now,
            read,
            put_back,
            settled: Settled::default(),
        };
        round.settle();
        Ok(round)
    }

    fn settle(&mut self) {
        self.settled = self.settled_with(&|value| self.inner.home.fits(value));
    }

    fn settled_with(&self, fits: &dyn Fn(&Value) -> bool) -> Settled {
        let rules = Rules {
            alike: &|one, other| self.inner.home.alike(one, other),
            fits,
            most: H::MOST,
        };
        self.list.settled(&self.group.me, &self.now, &rules)
    }

    /// How many of the others' changes the list doesn't have yet.
    fn waiting(&self) -> usize {
        self.settled.changes
    }

    /// Change what is shared, and save it, or leave it as it was.
    fn change<T>(&mut self, change: impl FnOnce(&mut List, &Inner<H>, &Group, &[Entry]) -> T) -> Result<T, Refused> {
        let answer = change(&mut self.list, self.inner, &self.group, &self.now);
        if *self.list != self.saved {
            let folder = self.inner.path.parent().map_or(Ok(()), std::fs::create_dir_all);
            let text = self.list.saved().to_string();
            if let Err(error) = folder.and_then(|()| files::replace(&self.inner.path, text.as_bytes(), 0o600)) {
                self.list.clone_from(&self.saved);
                return Err(Refused(500, format!("What is shared couldn't be saved: {error}")));
            }
            self.saved = self.list.clone();
        }
        self.settle();
        Ok(answer)
    }

    /// Take what the operator changed in the list since the last look.
    fn notice(&mut self) -> Result<(), Refused> {
        if self.read {
            let put_back = self.put_back;
            self.change(|list, inner, group, now| {
                let held = list.last();
                let alike = |one: &Value, other: &Value| inner.home.alike(one, other);
                list.noticed(&inner.log, &group.me, now, &alike, &list::since(H::KIND), put_back);
                if list.last() != held {
                    inner.home.changed(list, None);
                }
            })?;
            self.saved()?;
        }
        Ok(())
    }

    /// Put the others' changes in the list, unless they have to wait.
    fn take_over(&mut self) -> Result<(), Refused> {
        // What fits is only asked when there is something the list doesn't have, and never during a print.
        if !self.read || self.settled_with(&|_| true).changes == 0 || !list::idle() || !self.inner.home.ready() {
            return Ok(());
        }
        self.settle();
        if self.settled.changes == 0 {
            return Ok(());
        }
        let settled = std::mem::take(&mut self.settled);
        let next: Vec<Entry> = settled.list.iter().map(|(_, entry)| entry.clone()).collect();
        self.change(|list, inner, _, now| {
            list.replacing(&next);
            inner.home.changed(list, Some(now));
        })?;
        let replaced = self.inner.home.replace(&self.now, &settled);
        if !replaced.map_err(|error| Refused(500, error))? {
            return Ok(());
        }
        self.now.clone_from(&next);
        self.change(|list, _, _, _| list.replaced(&next))?;
        self.saved()
    }

    fn saved(&mut self) -> Result<(), Refused> {
        self.change(|list, inner, _, _| inner.home.saved(list))
    }

    fn questions(&self) -> Value {
        let asked = |question| list::asked(question, &|entry| self.inner.home.shown(entry));
        let questions: Vec<Value> = self.settled.questions.iter().map(asked).collect();
        let over = self.settled.over.iter();
        let over: Vec<Value> = over
            .map(|entry| json!({"name": entry.value["name"], "reason": "full"}))
            .collect();
        json!({"questions": questions, "not_shared": over})
    }
}

impl<H: Home> Owner for Shelf<H> {
    fn changes(&self, ask: &Ask) -> Answer {
        let round = self.round()?;
        Ok(round.list.page(&self.0.log, &round.group.me, ask))
    }

    fn take(&self, _from: &str, changes: &[Change]) -> Answer {
        // What was changed here before these arrived isn't a change to them.
        let mut round = Round::begin(&self.0)?;
        round.notice()?;
        let taken = round.change(|list, inner, group, _| list.take(&inner.log, &group.me, changes))?;
        drop(round);
        let round = self.round()?;
        let (log, last) = round.list.place();
        Ok(json!({"taken": taken, "waiting": round.waiting(), "log": log, "last": last}))
    }

    fn questions(&self) -> Answer {
        Ok(self.round()?.questions())
    }

    fn answer(&self, answers: &[(String, Verdict)]) -> Answer {
        let mut round = self.round()?;
        let questions = round.settled.questions.clone();
        round.change(|list, inner, group, _| list.answer(&inner.log, &group.me, &questions, answers))??;
        drop(round);
        Ok(self.round()?.questions())
    }
}
