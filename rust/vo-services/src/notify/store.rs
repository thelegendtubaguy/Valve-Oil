//! The destinations the operator set up, in a file only the printer's user reads, as an address holds the service's
//! token or password. It is outside the folders Moonraker serves, and no answer of this service has a whole address.

use std::io;
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard};

use serde_json::{json, Map, Value};
use vo_common::{files, jobs};

use super::log;
use super::text::Kind;

const LIMIT: u64 = 256 * 1024;
/// Among a destination's events, that the operator turned [`Kind::QueueRunout`] off while it gets pauses. With neither,
/// as releases without that kind saved it, it gets that kind when it gets pauses. So an update changes nothing in the
/// file or on paired printers, whose earlier releases keep both names as they keep any event they don't know.
const QUEUE_RUNOUT_OFF: &str = "queue_runout_off";

#[derive(Clone, Debug, PartialEq)]
pub struct Destination {
    pub id: u64,
    /// The same on every printer that shares it.
    pub uuid: String,
    pub name: String,
    /// Apprise's address, with its secrets.
    pub url: String,
    /// The service's name, whether it takes a photo, and the address without its secrets, as Apprise gave them.
    pub service: String,
    pub takes_photo: bool,
    pub address: String,
    /// The events it's told of, also ones only a later release on a paired printer knows. Leaving those out would take
    /// them from every printer.
    pub events: Vec<String>,
    pub photo: bool,
    /// What else a later release keeps of it.
    pub more: Map<String, Value>,
}

/// What this release keeps of a destination, `id` and `uuid` on this printer only.
const FIELDS: [&str; 9] = [
    "id",
    "uuid",
    "name",
    "url",
    "service",
    "takes_photo",
    "address",
    "events",
    "photo",
];

impl Destination {
    fn parse(value: &Value) -> Option<Destination> {
        let shared = Destination::from_shared(value.get("id")?.as_u64()?, "", value)?;
        let uuid = value["uuid"].as_str().unwrap_or("").to_string();
        Some(Destination { uuid, ..shared })
    }

    /// A destination from what paired printers share of it.
    pub fn from_shared(id: u64, uuid: &str, value: &Value) -> Option<Destination> {
        let text = |key: &str| value.get(key)?.as_str().map(str::to_string);
        Some(Destination {
            id,
            uuid: uuid.to_string(),
            name: text("name")?,
            url: text("url")?,
            service: text("service")?,
            takes_photo: value.get("takes_photo")?.as_bool()?,
            address: text("address")?,
            events: value
                .get("events")?
                .as_array()?
                .iter()
                .map(|event| event.as_str().map(str::to_string))
                .collect::<Option<_>>()?,
            photo: value.get("photo")?.as_bool()?,
            more: value
                .as_object()?
                .iter()
                .filter(|(field, _)| !FIELDS.contains(&field.as_str()))
                .map(|(field, value)| (field.clone(), value.clone()))
                .collect(),
        })
    }

    pub fn wants(&self, kind: Kind) -> bool {
        let named = |id: &str| self.events.iter().any(|event| event == id);
        named(kind.id()) || (kind == Kind::QueueRunout && named(Kind::Attention.id()) && !named(QUEUE_RUNOUT_OFF))
    }

    /// Take the events the operator picked, beside the `later` ones of [`Destination::unknown`].
    pub fn pick(&mut self, kinds: &[Kind], later: Vec<String>) {
        let off = kinds.contains(&Kind::Attention) && !kinds.contains(&Kind::QueueRunout);
        let picked = kinds.iter().map(|kind| kind.id().to_string());
        self.events = picked
            .chain(off.then(|| QUEUE_RUNOUT_OFF.to_string()))
            .chain(later)
            .collect();
    }

    /// The events and the fields only a later release knows.
    pub fn unknown(&self) -> (Vec<String>, Map<String, Value>) {
        let known = |event: &str| event == QUEUE_RUNOUT_OFF || Kind::parse(event).is_some();
        let later = self.events.iter().filter(|event| !known(event));
        (later.cloned().collect(), self.more.clone())
    }

    /// What Valve Oil UI gets, which is everything but the address's secrets.
    pub fn shown(&self) -> Value {
        let wanted = Kind::ALL.into_iter().filter(|kind| self.wants(*kind));
        let events: Vec<&str> = wanted.map(Kind::id).collect();
        json!({"id": self.id, "name": self.name, "service": self.service, "takes_photo": self.takes_photo,
               "address": self.address, "events": events, "photo": self.photo})
    }

    fn saved(&self) -> Value {
        let mut value = self.shared();
        value["id"] = json!(self.id);
        value["uuid"] = json!(self.uuid);
        value
    }

    /// What paired printers share of it, which is everything but this printer's own number. It holds the address's
    /// secrets.
    pub fn shared(&self) -> Value {
        let mut value = self.shown();
        value["url"] = json!(self.url);
        value["events"] = json!(self.events);
        if let Some(value) = value.as_object_mut() {
            value.shift_remove("id");
            value.extend(self.more.clone());
        }
        value
    }
}

/// The kinds a list names, once each in their own order; None for one this service doesn't know.
pub fn kinds(value: &Value) -> Option<Vec<Kind>> {
    let named: Vec<Kind> = value
        .as_array()?
        .iter()
        .map(|id| id.as_str().and_then(Kind::parse))
        .collect::<Option<_>>()?;
    Some(Kind::ALL.into_iter().filter(|kind| named.contains(kind)).collect())
}

/// The destinations, and the mark that tells this list from an earlier copy ([`crate::share::list`]).
type Marked = (Vec<Destination>, Option<String>);

pub struct Store {
    path: PathBuf,
    kept: Mutex<Marked>,
}

impl Store {
    /// The saved destinations. A file that can't be read, or only in part, is kept beside a new one without a mark, so
    /// what it lacks isn't deleted on paired printers. A destination without a UUID, which a release before paired
    /// printers saved, gets the one `was` knows for its address or a new one.
    pub fn open(path: PathBuf, was: &dyn Fn(&str) -> Option<String>) -> Store {
        let saved = jobs::read_json(&path, LIMIT).unwrap_or_default();
        let all = saved["destinations"].as_array();
        let mut destinations: Vec<Destination> = all.into_iter().flatten().filter_map(Destination::parse).collect();
        let whole = all.is_some_and(|all| all.len() == destinations.len());
        if !whole && path.exists() {
            log(&format!("{} can't be read and was set aside.", path.display()));
            let _ = std::fs::rename(&path, path.with_extension("json.unreadable"));
        }
        let mark = saved["mark"].as_str().filter(|_| whole).map(str::to_string);
        let named = destinations.iter().all(|destination| !destination.uuid.is_empty());
        for at in 0..destinations.len() {
            if destinations[at].uuid.is_empty() {
                let known =
                    was(&destinations[at].url).filter(|uuid| destinations.iter().all(|other| other.uuid != *uuid));
                destinations[at].uuid = known.unwrap_or_else(crate::share::uuid);
            }
        }
        let store = Store {
            path,
            kept: Mutex::new((destinations, mark)),
        };
        if !named || !(whole || store.is_empty()) {
            if let Err(error) = store.change(|_| ()) {
                log(&format!("{} couldn't be saved: {error}", store.path.display()));
            }
        }
        store
    }

    fn lock(&self) -> MutexGuard<'_, Marked> {
        self.kept.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    pub fn all(&self) -> Vec<Destination> {
        self.lock().0.clone()
    }

    pub fn marked(&self) -> Marked {
        self.lock().clone()
    }

    pub fn get(&self, id: u64) -> Option<Destination> {
        self.lock().0.iter().find(|destination| destination.id == id).cloned()
    }

    pub fn is_empty(&self) -> bool {
        self.lock().0.is_empty()
    }

    /// Change the destinations and save them; one that couldn't be saved leaves them as they were.
    pub fn change<T>(&self, change: impl FnOnce(&mut Vec<Destination>) -> T) -> io::Result<T> {
        self.save(|(destinations, _)| change(destinations))
    }

    /// Put a mark beside the destinations.
    pub fn mark(&self, mark: &str) -> io::Result<()> {
        self.save(|(_, there)| *there = Some(mark.to_string()))
    }

    fn save<T>(&self, change: impl FnOnce(&mut Marked) -> T) -> io::Result<T> {
        let mut kept = self.lock();
        let mut next = kept.clone();
        let answer = change(&mut next);
        let saved: Vec<Value> = next.0.iter().map(Destination::saved).collect();
        if let Some(folder) = self.path.parent() {
            std::fs::create_dir_all(folder)?;
        }
        let text = json!({"mark": next.1, "destinations": saved}).to_string();
        files::replace(&self.path, text.as_bytes(), 0o600)?;
        *kept = next;
        Ok(answer)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn destination(id: u64) -> Destination {
        Destination {
            id,
            uuid: format!("00000000-0000-4000-8000-{id:012}"),
            name: "Phone".into(),
            url: "ntfys://secret-topic".into(),
            service: "ntfy".into(),
            takes_photo: true,
            address: "ntfys://s...c".into(),
            events: vec!["attention".into(), "finished".into()],
            photo: false,
            more: Map::new(),
        }
    }

    #[test]
    fn destinations_come_back_from_a_file_only_the_user_reads() {
        let folder = std::env::temp_dir().join(format!("vo-notify-store-{}", std::process::id()));
        let path = folder.join("notifications.json");
        let store = Store::open(path.clone(), &|_| None);
        assert!(store.is_empty());
        store.change(|all| all.push(destination(1))).unwrap();
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(Store::open(path.clone(), &|_| None).all(), [destination(1)]);
        assert!(!destination(1).shown().to_string().contains("secret-topic"));

        // What can be read of a damaged one stays, without the mark.
        store.mark("one").unwrap();
        assert_eq!(Store::open(path.clone(), &|_| None).marked().1.as_deref(), Some("one"));
        let saved = json!({"mark": "one", "destinations": [destination(1).saved(), {"id": 2}]});
        std::fs::write(&path, saved.to_string()).unwrap();
        for _ in 0..2 {
            assert_eq!(
                Store::open(path.clone(), &|_| None).marked(),
                (vec![destination(1)], None)
            );
        }
        std::fs::write(&path, "{").unwrap();
        assert!(Store::open(path.clone(), &|_| None).is_empty());
        assert_eq!(
            std::fs::read_to_string(folder.join("notifications.json.unreadable")).unwrap(),
            "{"
        );
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_destination_of_an_earlier_release_gets_one_uuid_for_good() {
        let folder = std::env::temp_dir().join(format!("vo-notify-uuid-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let path = folder.join("notifications.json");
        let earlier = |id: u64| {
            let mut saved = destination(id).saved();
            saved.as_object_mut().unwrap().shift_remove("uuid");
            saved
        };
        std::fs::write(&path, json!({"destinations": [earlier(1), earlier(2)]}).to_string()).unwrap();
        let first = Store::open(path.clone(), &|_| None).all();
        assert_ne!(first[0].uuid, first[1].uuid);
        assert_eq!(
            Store::open(path.clone(), &|_| None).all(),
            first,
            "the second update makes none"
        );
        // An earlier release, back after a rolled back install, saves the file without them.
        std::fs::write(&path, json!({"destinations": [earlier(1), earlier(2)]}).to_string()).unwrap();
        let was = |url: &str| (url == "ntfys://secret-topic").then(|| first[0].uuid.clone());
        let again = Store::open(path.clone(), &was).all();
        assert_eq!(again[0], first[0]);
        assert_ne!(again[1].uuid, first[0].uuid);
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_service_that_gets_pauses_gets_queued_runouts_until_the_operator_turns_them_off() {
        let shown = |destination: &Destination| destination.shown()["events"].clone();
        // As an earlier release saved it, here or on a paired printer.
        let mut phone = destination(1);
        assert!(phone.wants(Kind::QueueRunout));
        assert_eq!(shown(&phone), json!(["attention", "queue_runout", "finished"]));
        assert_eq!(
            phone.shared()["events"],
            json!(["attention", "finished"]),
            "nothing changes for the others"
        );
        phone.events = vec!["finished".into()];
        assert!(!phone.wants(Kind::QueueRunout), "it gets no pauses");

        phone.events.push("layer".into());
        phone.pick(&[Kind::Attention, Kind::Finished], phone.unknown().0);
        assert!(!phone.wants(Kind::QueueRunout));
        assert_eq!(shown(&phone), json!(["attention", "finished"]));
        let again = Destination::from_shared(1, &phone.uuid, &phone.shared()).unwrap();
        assert!(!again.wants(Kind::QueueRunout), "off on every printer that shares it");
        assert_eq!(again.unknown().0, ["layer"]);

        phone.pick(&[Kind::QueueRunout], again.unknown().0);
        assert_eq!(phone.events, ["queue_runout", "layer"]);
        assert!(phone.wants(Kind::QueueRunout) && !phone.wants(Kind::Attention));
    }

    #[test]
    fn kinds_are_known_and_named_once() {
        assert_eq!(
            kinds(&json!(["finished", "attention", "finished"])),
            Some(vec![Kind::Attention, Kind::Finished])
        );
        assert_eq!(kinds(&json!(["finished", "layer"])), None);
        assert_eq!(kinds(&json!("finished")), None);
    }
}
