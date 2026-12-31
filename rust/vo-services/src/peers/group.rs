//! This printer's identity, the printers it's paired with and their keys, and what it shares, in `printers.json`.
//!
//! The list of printers is the same on every printer of the group once they have talked. Each printer's entry has a
//! count that goes up when the printer is added or removed. A removal is an entry too, and the higher count wins, a
//! removal when they are equal, so an old copy of the list can't bring a printer back ([`Group::merge`]). A printer
//! that is told of its own removal leaves the group.
//!
//! A printer's own word doesn't raise its count, so one that was removed can't undo that at a printer that hasn't heard
//! of it. Being paired again does, which the printer it paired with tells the others. Counts end at [`MAX_COUNT`], where
//! a removal wins for good, and a printer whose own got there is paired again as a new one ([`Group::renew_spent`]).
//!
//! Everything taken from another printer is kept to a length and a number that this file can hold and is read back with.
//! An entry that isn't one is left out, and the others count.
//!
//! A printer keeps the keys of the printers it was paired with only to tell them, sealed, that they aren't any more. A
//! refusal without the key can come from any device, and so never unpairs.
//!
//! Each two printers have a key of their own, which they agree on when they first talk ([`super::link`]), signing with
//! the Ed25519 keys whose public halves are in the list. A public key belongs to its ID for good.

use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::net::Ipv4Addr;
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};
use vo_common::files;
use vo_common::random::{hex, unhex};

use super::seal::{derive, Id, Public, Secret, Signer};
use super::{log, Kind};

/// The most printers in a group. Nothing sent or kept depends on it.
pub const MAX_PRINTERS: usize = 16;
/// The most printers kept in the list. More than a group takes can come only from printers of it that were paired apart.
const MAX_LISTED: usize = 64;
/// The most removals kept. Past it the oldest go, so a printer that was off for all of those since could bring one back.
const MAX_REMOVED: usize = 64;
/// The most keys kept for one printer.
const MAX_KEYS: usize = 4;
/// The most offers turned down that are kept.
const MAX_DISMISSED: usize = 64;
const MAX_FILE: u64 = 1024 * 1024;
/// The longest name of a printer kept, in characters.
const MAX_NAME: usize = 60;
/// The highest count there is, far past any that is reached by pairing.
const MAX_COUNT: u64 = 1 << 50;

/// A printer's name, model, or release as another printer sent it, cut to a length a page can show.
pub fn text(value: &Value) -> String {
    let text: String = value
        .as_str()
        .unwrap_or("")
        .chars()
        .filter(|character| !character.is_control())
        .take(MAX_NAME)
        .collect();
    text.trim().to_string()
}

/// The names of a group's printers as another printer sent them.
pub fn names(value: &Value) -> Vec<String> {
    let list = value.as_array().into_iter().flatten();
    list.take(MAX_LISTED).map(text).collect()
}

/// The count `more` past `count`.
fn after(count: u64, more: u64) -> u64 {
    count.saturating_add(more).min(MAX_COUNT)
}

/// A printer's entry in the list as printers send it to each other.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub id: Id,
    pub count: u64,
    pub removed: bool,
    pub public: Public,
    pub name: String,
    pub model: String,
    pub address: Option<Ipv4Addr>,
}

impl Entry {
    pub fn json(&self) -> Value {
        let mut entry = json!({"id": self.id.to_string(), "count": self.count, "removed": self.removed,
                               "public": hex(&self.public)});
        if !self.removed {
            entry["name"] = json!(self.name);
            entry["model"] = json!(self.model);
            entry["address"] = json!(self.address.map(|address| address.to_string()));
        }
        entry
    }

    pub fn parse(value: &Value) -> Option<Entry> {
        Some(Entry {
            id: Id::parse(value["id"].as_str()?)?,
            count: value["count"].as_u64()?.min(MAX_COUNT),
            removed: value["removed"].as_bool()?,
            public: unhex(value["public"].as_str()?)?,
            name: text(&value["name"]),
            model: text(&value["model"]),
            address: value["address"].as_str().and_then(|address| address.parse().ok()),
        })
    }

    /// The entries in a list, or None when it isn't a list.
    pub fn list(value: &Value) -> Option<Vec<Entry>> {
        Some(value.as_array()?.iter().filter_map(Entry::parse).collect())
    }
}

/// A printer that is or was in the group.
#[derive(Clone, Debug, PartialEq)]
pub struct Member {
    pub count: u64,
    pub removed: bool,
    pub public: Public,
    /// The one that last worked comes first.
    pub keys: Vec<Secret>,
    pub name: String,
    pub model: String,
    pub version: String,
    /// Where its key was last checked.
    pub address: Option<Ipv4Addr>,
    /// When it last answered, in seconds since 1970.
    pub seen: Option<u64>,
}

/// A printer of a group this one left.
#[derive(Clone, Debug, PartialEq)]
struct Former {
    public: Public,
    keys: Vec<Secret>,
}

/// A printer accepted here that hasn't used its key yet.
#[derive(Clone, Debug, PartialEq)]
pub struct Accepted {
    pub id: Id,
    pub key: Secret,
    /// What the others in its group are called, as the operator was asked.
    pub others: Vec<String>,
    /// The list of both groups, once it sent its own.
    pub joined: Option<Vec<Entry>>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Group {
    pub me: Id,
    /// This printer's own count.
    count: u64,
    /// What this printer's own key is made from ([`Signer`]).
    sign: Secret,
    /// The highest run this printer had in the gossip ([`super::gossip::Name`]).
    pub run: u64,
    /// The kinds shared, by [`Kind`]'s order.
    share: [bool; Kind::ALL.len()],
    /// A UUID for each kind shared now, made when its switch was turned on or the first printer was paired. The
    /// services that keep what is shared start over with another one, as in a first pairing.
    since: BTreeMap<Kind, Id>,
    members: BTreeMap<Id, Member>,
    /// The printers of a group this printer left, to tell them so.
    former: BTreeMap<Id, Former>,
    /// The printers not offered any more.
    dismissed: Vec<Id>,
    pub accepted: Option<Accepted>,
}

/// What a list from another printer changed.
#[derive(Debug, Default, PartialEq)]
pub struct Merged {
    /// This printer was taken out of the group.
    pub left: bool,
    /// Addresses the sender has for printers.
    pub addresses: Vec<(Id, Ipv4Addr)>,
}

impl Group {
    pub fn new() -> Group {
        Group {
            me: Id::new(),
            count: 1,
            sign: Secret::new(),
            run: 0,
            share: [true; Kind::ALL.len()],
            since: BTreeMap::new(),
            members: BTreeMap::new(),
            former: BTreeMap::new(),
            dismissed: Vec::new(),
            accepted: None,
        }
    }

    pub fn shares(&self, kind: Kind) -> bool {
        self.share[kind.switch() as usize]
    }

    pub fn set_share(&mut self, kind: Kind, on: bool) {
        self.share[kind.switch() as usize] = on;
    }

    /// The models of the group, with this printer's.
    pub fn models(&self, own: &str) -> BTreeSet<String> {
        let others = self.printers().map(|(_, member)| member.model.clone());
        others.chain([own.to_string()]).collect()
    }

    pub fn since(&self) -> &BTreeMap<Kind, Id> {
        &self.since
    }

    fn renew_since(&mut self) {
        let paired = self.is_paired();
        for kind in Kind::ALL {
            if paired && self.shares(kind) {
                self.since.entry(kind).or_default();
            } else {
                self.since.remove(&kind);
            }
        }
    }

    /// The printers in the group, without this one.
    pub fn printers(&self) -> impl Iterator<Item = (Id, &Member)> {
        self.members
            .iter()
            .filter(|(_, member)| !member.removed)
            .map(|(id, member)| (*id, member))
    }

    pub fn is_paired(&self) -> bool {
        self.printers().next().is_some()
    }

    pub fn printer(&self, id: Id) -> Option<&Member> {
        self.members.get(&id).filter(|member| !member.removed)
    }

    pub fn printer_mut(&mut self, id: Id) -> Option<&mut Member> {
        self.members.get_mut(&id).filter(|member| !member.removed)
    }

    pub fn signer(&self) -> Signer {
        Signer::new(&self.sign)
    }

    /// The public key of a printer that is or was in the group.
    pub fn public(&self, id: Id) -> Option<Public> {
        let member = self.members.get(&id).map(|member| member.public);
        member.or_else(|| Some(self.former.get(&id)?.public))
    }

    pub fn is_dismissed(&self, id: Id) -> bool {
        self.dismissed.contains(&id)
    }

    pub fn dismiss(&mut self, id: Id) {
        if !self.is_dismissed(id) {
            if self.dismissed.len() >= MAX_DISMISSED {
                self.dismissed.remove(0);
            }
            self.dismissed.push(id);
        }
    }

    /// The list, this printer included, which is called `name` and is a `model`.
    pub fn entries(&self, name: &str, model: &str) -> Vec<Entry> {
        let me = Entry {
            id: self.me,
            count: self.count,
            removed: false,
            public: self.signer().public(),
            name: name.to_string(),
            model: model.to_string(),
            address: None,
        };
        let members = self.members.iter().map(|(id, member)| Entry {
            id: *id,
            count: member.count,
            removed: member.removed,
            public: member.public,
            name: member.name.clone(),
            model: member.model.clone(),
            address: member.address,
        });
        std::iter::once(me).chain(members).collect()
    }

    /// The same text on every printer with the same list.
    pub fn digest(&self) -> String {
        let mut entries: Vec<(Id, u64, bool)> = self
            .members
            .iter()
            .map(|(id, member)| (*id, member.count, member.removed))
            .collect();
        entries.push((self.me, self.count, false));
        entries.sort();
        let bytes: Vec<u8> = entries
            .iter()
            .flat_map(|(id, count, removed)| {
                let mut entry = id.0.to_vec();
                entry.extend_from_slice(&count.to_be_bytes());
                entry.push(u8::from(*removed));
                entry
            })
            .collect();
        hex(&derive(&bytes, b"", &[b"valve-oil peers list"])[..8])
    }

    /// Take what is newer in a list from `from`, a printer of the group. What it says of its own count isn't taken.
    pub fn merge(&mut self, from: Id, entries: &[Entry]) -> Merged {
        self.take(entries, Some(from))
    }

    /// Take the list of two groups that become one, as [`Group::joined`] makes it.
    pub fn join(&mut self, entries: &[Entry]) -> Merged {
        self.take(entries, None)
    }

    fn take(&mut self, entries: &[Entry], from: Option<Id>) -> Merged {
        let mut merged = Merged::default();
        if let Some(entry) = entries.iter().find(|entry| entry.id == self.me) {
            if entry.removed && entry.count >= self.count {
                self.leave(entry.count);
                merged.left = true;
                return merged;
            }
            self.count = self.count.max(entry.count);
        }
        let me = self.me;
        for entry in entries.iter().filter(|entry| entry.id != me) {
            let known = self.members.get(&entry.id).map(|member| (member.count, member.removed));
            let newer = known.is_none_or(|known| (entry.count, entry.removed) > known);
            let room = known.is_some() || entry.removed || self.printers().count() < MAX_LISTED;
            if newer && room && (entry.removed || from != Some(entry.id)) {
                self.put(entry);
            }
            if let (false, Some(address), true) = (entry.removed, entry.address, self.printer(entry.id).is_some()) {
                merged.addresses.push((entry.id, address));
            }
        }
        self.trim();
        merged
    }

    fn put(&mut self, entry: &Entry) {
        let former = self.former.remove(&entry.id);
        let public = former.as_ref().map_or(entry.public, |former| former.public);
        let member = self.members.entry(entry.id).or_insert_with(|| Member {
            count: 0,
            removed: false,
            public,
            keys: former.map(|former| former.keys).unwrap_or_default(),
            name: String::new(),
            model: String::new(),
            version: String::new(),
            address: None,
            seen: None,
        });
        member.count = entry.count;
        member.removed = entry.removed;
        if entry.removed {
            (member.name, member.model, member.version) = Default::default();
            member.address = None;
        }
        if !entry.name.is_empty() {
            member.name = entry.name.clone();
        }
        if !entry.model.is_empty() {
            member.model = entry.model.clone();
        }
        if !entry.removed {
            self.dismissed.retain(|id| *id != entry.id);
        }
    }

    fn trim(&mut self) {
        while self.members.values().filter(|member| member.removed).count() > MAX_REMOVED {
            let oldest = self
                .members
                .iter()
                .filter(|(_, member)| member.removed)
                .min_by_key(|(_, member)| member.count)
                .map(|(id, _)| *id);
            match oldest {
                Some(id) => self.members.remove(&id),
                None => return,
            };
        }
    }

    /// The list of two groups that become one, for the two printers `pair` in them. Whoever is in either is in it, also
    /// a printer the other group had removed, as the operator was asked about all of them.
    pub fn joined(ours: &[Entry], theirs: &[Entry], pair: [Id; 2]) -> Vec<Entry> {
        let mut all: BTreeMap<Id, Entry> = BTreeMap::new();
        for entry in ours.iter().chain(theirs) {
            let Some(known) = all.get_mut(&entry.id) else {
                all.insert(entry.id, entry.clone());
                continue;
            };
            let both = known.count.max(entry.count);
            let mut joined = if known.removed || known.address.is_none() && !entry.removed {
                entry.clone()
            } else {
                known.clone()
            };
            // Past the count a removal had, so no copy of that removal counts any more.
            joined.count = after(both, u64::from(known.removed != entry.removed));
            *known = joined;
        }
        for id in pair {
            if let Some(entry) = all.get_mut(&id) {
                entry.removed = false;
            }
        }
        all.into_values().collect()
    }

    /// Whether a list has more printers than a group holds.
    pub fn too_many(entries: &[Entry]) -> bool {
        entries.iter().filter(|entry| !entry.removed).count() > MAX_PRINTERS
    }

    /// Take a printer out of the group. It isn't offered again.
    pub fn remove(&mut self, id: Id) {
        let Some(member) = self.printer(id) else {
            return;
        };
        let entry = Entry {
            id,
            count: after(member.count, 1),
            removed: true,
            public: member.public,
            name: String::new(),
            model: String::new(),
            address: None,
        };
        self.put(&entry);
        self.trim();
        self.dismiss(id);
    }

    /// Leave the group, removed with `count` or by this printer's own operator.
    pub fn leave(&mut self, count: u64) {
        // Kept past the removal's, so this printer can be paired again.
        self.count = after(self.count.max(count), 1);
        for (id, member) in std::mem::take(&mut self.members) {
            if !member.removed {
                self.dismiss(id);
                let former = Former {
                    public: member.public,
                    keys: member.keys,
                };
                self.former.insert(id, former);
            }
        }
        while self.former.len() > MAX_REMOVED {
            self.former.pop_first();
        }
        self.accepted = None;
    }

    /// Whether this printer's count is at its end and it is in no group, so no list would take it in any more.
    pub fn is_spent(&self) -> bool {
        self.count >= MAX_COUNT && !self.is_paired()
    }

    /// Start again as a new printer, which can be paired, when no list would take this one in any more. Only a printer
    /// of the group that sends such a count brings that about.
    pub fn renew_spent(&mut self) {
        if self.is_spent() {
            let new = Group::new();
            (self.me, self.count, self.sign) = (new.me, new.count, new.sign);
            self.former.clear();
            self.accepted = None;
        }
    }

    /// The keys a printer's sealed request may have.
    pub fn keys(&self, id: Id) -> Vec<Secret> {
        let known = self.members.get(&id).map(|member| &member.keys);
        let known = known.or_else(|| Some(&self.former.get(&id)?.keys));
        known.cloned().unwrap_or_default()
    }

    /// What a printer that isn't in the group with this one is told: whose removal, and its count.
    pub fn removal(&self, id: Id) -> Option<Entry> {
        let (gone, count, public) = match self.members.get(&id) {
            Some(member) if member.removed => (id, member.count, member.public),
            Some(_) => return None,
            // This printer left.
            None if self.former.contains_key(&id) => {
                let count = if self.count < MAX_COUNT {
                    self.count - 1
                } else {
                    MAX_COUNT
                };
                (self.me, count, self.signer().public())
            }
            None => return None,
        };
        Some(Entry {
            id: gone,
            count,
            removed: true,
            public,
            name: String::new(),
            model: String::new(),
            address: None,
        })
    }

    /// The printer's keys now, after pairing with it.
    pub fn pair(&mut self, id: Id, key: Secret) {
        if let Some(member) = self.printer_mut(id) {
            member.keys = vec![key];
        }
    }

    /// Keep a key this printer and `id` just agreed on.
    pub fn learn(&mut self, id: Id, key: Secret) {
        let member = self.members.get_mut(&id).map(|member| &mut member.keys);
        if let Some(keys) = member.or_else(|| Some(&mut self.former.get_mut(&id)?.keys)) {
            keys.insert(0, key);
            keys.truncate(MAX_KEYS);
        }
    }

    /// Put the key that worked first.
    pub fn prefer(&mut self, id: Id, key: &Secret) {
        let member = self.members.get_mut(&id).map(|member| &mut member.keys);
        let keys = member.or_else(|| Some(&mut self.former.get_mut(&id)?.keys));
        if let Some((keys, at)) = keys.and_then(|keys| keys.iter().position(|known| known == key).map(|at| (keys, at)))
        {
            keys[..=at].rotate_right(1);
        }
    }

    #[cfg(test)]
    pub fn read_back(&self) -> Group {
        Group::parse(&self.json()).unwrap()
    }

    fn json(&self) -> Value {
        let keys = |keys: &[Secret]| -> Vec<String> { keys.iter().map(Secret::text).collect() };
        let share: Map<String, Value> = Kind::switches()
            .map(|kind| (kind.name().to_string(), json!(self.shares(kind))))
            .collect();
        let since: Map<String, Value> = self
            .since
            .iter()
            .map(|(kind, id)| (kind.name().to_string(), json!(id.to_string())))
            .collect();
        let members: Vec<Value> = self
            .members
            .iter()
            .map(|(id, member)| {
                json!({"id": id.to_string(), "count": member.count, "removed": member.removed,
                       "public": hex(&member.public), "keys": keys(&member.keys), "name": member.name, "model": member.model,
                       "version": member.version, "address": member.address.map(|address| address.to_string()),
                       "seen": member.seen})
            })
            .collect();
        let former: Vec<Value> = self
            .former
            .iter()
            .map(|(id, known)| json!({"id": id.to_string(), "public": hex(&known.public), "keys": keys(&known.keys)}))
            .collect();
        let accepted = self.accepted.as_ref().map(|accepted| {
            let list = |entries: &Vec<Entry>| -> Vec<Value> { entries.iter().map(Entry::json).collect() };
            json!({"id": accepted.id.to_string(), "key": accepted.key.text(), "others": accepted.others,
                   "printers": accepted.joined.as_ref().map(list)})
        });
        json!({"id": self.me.to_string(), "count": self.count, "sign": self.sign.text(), "run": self.run,
               "share": share, "since": since, "printers": members, "former": former, "accepted": accepted,
               "dismissed": self.dismissed.iter().map(Id::to_string).collect::<Vec<_>>()})
    }

    fn parse(value: &Value) -> Option<Group> {
        let id = |value: &Value| Id::parse(value.as_str()?);
        let key = |value: &Value| Secret::parse(value.as_str()?);
        let keys = |value: &Value| -> Vec<Secret> { value.as_array().into_iter().flatten().filter_map(key).collect() };
        let mut group = Group {
            me: id(&value["id"])?,
            count: value["count"].as_u64()?.clamp(1, MAX_COUNT),
            sign: key(&value["sign"])?,
            run: value["run"].as_u64()?,
            ..Group::new()
        };
        for kind in Kind::switches() {
            // A switch this file doesn't have is one a later release added, which starts on.
            group.set_share(kind, value["share"][kind.name()].as_bool().unwrap_or(true));
        }
        for kind in Kind::ALL {
            if let Some(since) = id(&value["since"][kind.name()]) {
                group.since.insert(kind, since);
            }
        }
        for printer in value["printers"].as_array()? {
            let Some(entry) = Entry::parse(printer) else {
                continue;
            };
            let member = Member {
                count: entry.count,
                removed: entry.removed,
                public: entry.public,
                keys: keys(&printer["keys"]),
                name: entry.name,
                model: entry.model,
                version: text(&printer["version"]),
                address: entry.address,
                seen: printer["seen"].as_u64(),
            };
            group.members.insert(entry.id, member);
        }
        for printer in value["former"].as_array()? {
            let public = printer["public"].as_str().and_then(unhex);
            if let (Some(id), Some(public)) = (id(&printer["id"]), public) {
                let keys = keys(&printer["keys"]);
                group.former.insert(id, Former { public, keys });
            }
        }
        let accepted = &value["accepted"];
        if let (Some(id), Some(key)) = (id(&accepted["id"]), key(&accepted["key"])) {
            group.accepted = Some(Accepted {
                id,
                key,
                others: names(&accepted["others"]),
                joined: Entry::list(&accepted["printers"]),
            });
        }
        group.dismissed = value["dismissed"].as_array()?.iter().filter_map(id).collect();
        Some(group)
    }
}

/// The group and its file.
pub struct Book {
    path: PathBuf,
    /// The group without keys, for the services that keep what is shared.
    public: PathBuf,
    group: Result<Group, String>,
    name: String,
    published: Option<Value>,
    write: Write,
}

/// [`files::replace`], or without its wait for the storage in a test that saves a thousand times.
type Write = fn(&Path, &[u8], u32) -> io::Result<()>;

impl Book {
    pub fn open(path: PathBuf, public: PathBuf) -> Book {
        Book::with(path, public, files::replace)
    }

    pub fn with(path: PathBuf, public: PathBuf, write: Write) -> Book {
        let mut book = Book {
            write,
            path,
            public,
            group: Err(String::new()),
            name: String::new(),
            published: None,
        };
        book.load();
        book
    }

    fn load(&mut self) {
        self.group = read(&self.path).and_then(|group| match group {
            Some(group) => Ok(group),
            None => {
                let group = Group::new();
                save(&self.path, &group, self.write)?;
                Ok(group)
            }
        });
        match &self.group {
            // Also for a kind that a later release added.
            Ok(_) => {
                if let Err(message) = self.change(|_| ()) {
                    log(&format!("Paired printers: {message}"));
                }
            }
            Err(message) => log(&format!("Paired printers: {message}")),
        }
        self.publish();
    }

    /// The group, or why its file can't be used. The file is tried again each time.
    pub fn group(&mut self) -> Result<&Group, String> {
        if self.group.is_err() {
            self.load();
        }
        self.group.as_ref().map_err(String::clone)
    }

    /// The group as it was last read or saved.
    pub fn known(&self) -> Option<&Group> {
        self.group.as_ref().ok()
    }

    /// Change the group and save it. A change that can't be saved isn't made.
    pub fn change<T>(&mut self, change: impl FnOnce(&mut Group) -> T) -> Result<T, String> {
        let mut group = self.group()?.clone();
        let made = change(&mut group);
        group.renew_since();
        if self.group.as_ref() != Ok(&group) {
            save(&self.path, &group, self.write)?;
            self.group = Ok(group);
            self.publish();
        }
        Ok(made)
    }

    /// What this printer is called, for the services that keep what is shared.
    pub fn called(&mut self, name: &str) {
        if self.name != name {
            self.name = name.to_string();
            self.publish();
        }
    }

    fn publish(&mut self) {
        let Ok(group) = &self.group else { return };
        let printers: Vec<Value> = group
            .printers()
            .map(|(id, member)| json!({"id": id.to_string(), "name": member.name}))
            .collect();
        let since: Map<String, Value> = group
            .since
            .iter()
            .map(|(kind, id)| (kind.name().to_string(), json!(id.to_string())))
            .collect();
        let public = json!({"id": group.me.to_string(), "name": self.name, "printers": printers, "since": since});
        if self.published.as_ref() == Some(&public) {
            return;
        }
        match (self.write)(&self.public, public.to_string().as_bytes(), 0o600) {
            Ok(()) => self.published = Some(public),
            Err(error) => log(&format!("Couldn't save {}: {error}", self.public.display())),
        }
    }
}

fn save(path: &Path, group: &Group, write: Write) -> Result<(), String> {
    let text = format!("{}\n", group.json());
    path.parent()
        .map_or(Ok(()), std::fs::create_dir_all)
        .and_then(|()| write(path, text.as_bytes(), 0o600))
        .map_err(|error| format!("The list of paired printers couldn't be saved: {error}"))
}

/// The group in the file, or None without one. A file that isn't one, as damaged storage leaves it, is kept beside it
/// and the printer starts again unpaired, since nothing can be read from it.
fn read(path: &Path) -> Result<Option<Group>, String> {
    let unreadable = |error: io::Error| format!("The list of paired printers couldn't be read: {error}");
    let bytes = match std::fs::metadata(path) {
        Ok(found) if found.len() > MAX_FILE => Vec::new(),
        Ok(_) => std::fs::read(path).map_err(unreadable)?,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(unreadable(error)),
    };
    if let Some(group) = serde_json::from_slice(&bytes).ok().as_ref().and_then(Group::parse) {
        return Ok(Some(group));
    }
    let aside = path.with_extension("json.damaged");
    std::fs::rename(path, &aside).map_err(unreadable)?;
    log(&format!(
        "{} was damaged and is kept as {}. This printer isn't paired any more.",
        path.display(),
        aside.display()
    ));
    Ok(None)
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    pub fn folder(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("vo-peers-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn book(dir: &Path) -> Book {
        Book::open(dir.join("printers.json"), dir.join("group.json"))
    }

    fn list(group: &Group) -> Vec<Entry> {
        group.entries("", "")
    }

    /// Pair two groups as the pairing does.
    fn pair(one: &mut Group, other: &mut Group) {
        let key = Secret::new();
        let joined = Group::joined(&list(one), &list(other), [one.me, other.me]);
        assert!(!one.join(&joined).left && !other.join(&joined).left);
        one.pair(other.me, key.clone());
        other.pair(one.me, key);
    }

    /// Two printers compare their lists.
    fn meet(one: &mut Group, other: &mut Group) {
        if !other.merge(one.me, &list(one)).left {
            one.merge(other.me, &list(other));
        }
    }

    fn names(group: &Group) -> Vec<Id> {
        let mut ids: Vec<Id> = group.printers().map(|(id, _)| id).chain([group.me]).collect();
        ids.sort();
        ids
    }

    fn all(groups: &[&Group]) -> Vec<Id> {
        let mut ids: Vec<Id> = groups.iter().map(|group| group.me).collect();
        ids.sort();
        ids
    }

    #[test]
    fn a_third_printer_reaches_one_that_was_off() {
        let (mut max, mut plus, mut smart) = (Group::new(), Group::new(), Group::new());
        pair(&mut max, &mut plus);
        pair(&mut smart, &mut max);
        let everyone = all(&[&max, &plus, &smart]);
        assert_eq!(names(&smart), everyone);
        // The Plus 5 is off.
        assert!(plus.printer(smart.me).is_none());
        meet(&mut plus, &mut max);
        assert_eq!(names(&plus), everyone);
        meet(&mut plus, &mut smart);
        assert_eq!(max.digest(), plus.digest());
        assert_eq!(max.digest(), smart.digest());
    }

    #[test]
    fn two_printers_of_a_group_pair_with_new_ones_at_the_same_time() {
        let (mut a, mut b, mut c, mut d) = (Group::new(), Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        // Neither of the new two has met the other, nor the other printer of the pair.
        pair(&mut a, &mut c);
        pair(&mut b, &mut d);
        meet(&mut a, &mut b);
        meet(&mut a, &mut c);
        meet(&mut b, &mut d);
        meet(&mut a, &mut c);
        let everyone = all(&[&a, &b, &c, &d]);
        for group in [&a, &b, &c, &d] {
            assert_eq!(names(group), everyone);
        }
    }

    #[test]
    fn a_removal_wins_over_an_old_copy() {
        let (mut a, mut b, mut c) = (Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        pair(&mut a, &mut c);
        meet(&mut a, &mut b);
        let old = a.clone();
        a.remove(b.me);
        assert!(a.printer(b.me).is_none());
        meet(&mut a, &mut c);
        // The copy from before the removal, put back on the printer that made it, takes the removal again.
        let mut restored = old;
        meet(&mut restored, &mut c);
        assert!(restored.printer(b.me).is_none());
        // The removed printer is told so, sealed, and leaves. It can still tell the others that it left.
        let told = a.removal(b.me).unwrap();
        assert!(b.merge(a.me, &[told]).left);
        assert!(!b.is_paired());
        let left = b.removal(c.me).unwrap();
        assert_eq!((left.id, left.removed), (b.me, true));
        assert!(!c.merge(b.me, &[left]).left);
        assert!(b.removal(Id::new()).is_none());
    }

    #[test]
    fn a_removed_printer_can_be_paired_again() {
        let (mut a, mut b, mut c) = (Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        pair(&mut a, &mut c);
        meet(&mut a, &mut b);
        a.remove(b.me);
        meet(&mut a, &mut c);
        let told = a.removal(b.me).unwrap();
        b.merge(a.me, &[told]);
        pair(&mut b, &mut a);
        // Also where the removal is all that was heard.
        meet(&mut a, &mut c);
        assert_eq!(names(&c), all(&[&a, &b, &c]));
        assert!(!c.merge(b.me, &list(&b)).left);
        // A printer that leaves by itself, with one that hears of it only later.
        let own = b.clone();
        b.leave(0);
        assert!(b.removal(a.me).is_some_and(|gone| gone.count >= own.count));
        pair(&mut c, &mut b);
        meet(&mut c, &mut a);
        assert_eq!(names(&a), all(&[&a, &b, &c]));
    }

    #[test]
    fn a_removed_printer_cant_undo_that_itself() {
        let (mut a, mut b, mut c) = (Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        pair(&mut a, &mut c);
        meet(&mut a, &mut b);
        // The Plus 5 is off while the Max 4 removes the Smart 5, which reaches the Plus 5 first.
        a.remove(c.me);
        for count in [2, 3, 1000, MAX_COUNT] {
            c.count = count;
            assert!(!b.merge(c.me, &list(&c)).left);
        }
        meet(&mut b, &mut a);
        assert!(b.printer(c.me).is_none() && a.printer(c.me).is_none());
        assert_eq!(a.digest(), b.digest());
        // Paired again with one of them, it is back, also at the one that was off.
        c.count = 1;
        assert!(c.merge(a.me, &[a.removal(c.me).unwrap()]).left);
        pair(&mut c, &mut a);
        b.merge(c.me, &list(&c));
        assert!(b.printer(c.me).is_none());
        meet(&mut b, &mut a);
        assert_eq!(names(&b), all(&[&a, &b, &c]));
    }

    #[test]
    fn a_count_at_its_end_costs_nobody_the_group() {
        let dir = folder("counts");
        let (mut a, mut b, mut c, mut d) = (Group::new(), Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        pair(&mut a, &mut c);
        pair(&mut a, &mut d);
        meet(&mut a, &mut b);
        meet(&mut a, &mut c);
        // The Smart 5 sends the highest counts there can be, for the others and more than a printer takes.
        let mut sent = list(&a);
        sent[0].count = MAX_COUNT;
        let mut sent: Vec<Value> = sent.iter().map(Entry::json).collect();
        for entry in sent.iter_mut().filter(|entry| entry["id"] == json!(c.me.to_string())) {
            entry["count"] = json!(u64::MAX);
        }
        let sent = Entry::list(&json!(sent)).unwrap();
        a.merge(d.me, &sent);
        b.merge(d.me, &sent);
        // The Plus 5 is removed on the Max 4, whose file is read back and whose list the others take.
        a.remove(c.me);
        save(&dir.join("printers.json"), &a, files::replace).unwrap();
        assert_eq!(read(&dir.join("printers.json")).unwrap().unwrap(), a);
        let of_a = Entry::list(&json!(list(&a).iter().map(Entry::json).collect::<Vec<_>>())).unwrap();
        assert_eq!(of_a.len(), 4);
        b.merge(a.me, &of_a);
        assert_eq!(names(&b), all(&[&a, &b, &d]));
        // The removed one and the Max 4, which leaves, are paired again as new printers, and nobody brings the old back.
        assert!(c.merge(a.me, &[a.removal(c.me).unwrap()]).left);
        let old = [a.me, c.me];
        a.leave(0);
        b.merge(a.me, &[a.removal(b.me).unwrap()]);
        assert_eq!(names(&b), all(&[&b, &d]));
        for (group, old) in [&mut a, &mut c].into_iter().zip(old) {
            assert!(group.is_spent());
            group.renew_spent();
            assert!(!group.is_spent() && group.me != old);
            pair(&mut b, group);
        }
        meet(&mut a, &mut b);
        assert_eq!(names(&a), all(&[&a, &b, &c, &d]));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn an_entry_that_isnt_one_costs_only_itself() {
        let dir = folder("entries");
        let (mut a, mut b, mut c) = (Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut b);
        pair(&mut a, &mut c);
        let bad = [
            json!(null),
            json!({"id": 5}),
            json!({"id": Id::new().to_string(), "count": -1}),
        ];
        let mut sent: Vec<Value> = list(&a).iter().map(Entry::json).collect();
        sent.splice(0..0, bad.clone());
        b.merge(a.me, &Entry::list(&json!(sent)).unwrap());
        assert_eq!(names(&b), all(&[&a, &b, &c]));
        let mut file = a.json();
        for part in ["printers", "former", "dismissed"] {
            file[part].as_array_mut().unwrap().extend(bad.clone());
        }
        let path = dir.join("printers.json");
        std::fs::write(&path, file.to_string()).unwrap();
        assert_eq!(read(&path).unwrap().unwrap(), a);
        // However much another printer sends, the file can be read back.
        let flood = |number: u32| Entry {
            id: Id::new(),
            count: 1,
            removed: number.is_multiple_of(2),
            public: [7; 32],
            name: "\u{10FFFF}".repeat(MAX_NAME),
            model: "\u{10FFFF}".repeat(MAX_NAME),
            address: Some(Ipv4Addr::new(192, 168, 100, 100)),
        };
        a.merge(b.me, &(0..5000).map(flood).collect::<Vec<_>>());
        assert_eq!(a.printers().count(), MAX_LISTED);
        save(&path, &a, files::replace).unwrap();
        assert_eq!(read(&path).unwrap().unwrap(), a);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_longest_list_fits_in_a_request() {
        let mut group = Group::new();
        for number in 0..MAX_REMOVED + MAX_PRINTERS + 9 {
            let mut other = Group::new();
            pair(&mut group, &mut other);
            let member = group.printer_mut(other.me).unwrap();
            (member.name, member.model) = ("\u{10FFFF}".repeat(MAX_NAME), "\u{10FFFF}".repeat(MAX_NAME));
            member.address = Some(Ipv4Addr::new(192, 168, 100, 100));
            member.count = MAX_COUNT - 1;
            if number >= MAX_PRINTERS - 1 {
                group.remove(other.me);
            }
        }
        let list: Vec<Value> = group
            .entries(&"\u{10FFFF}".repeat(MAX_NAME), "max4")
            .iter()
            .map(Entry::json)
            .collect();
        assert_eq!(list.len(), MAX_PRINTERS + MAX_REMOVED);
        let others = vec!["\u{10FFFF}".repeat(MAX_NAME); MAX_PRINTERS - 1];
        let share = super::super::protocols_json(&super::super::own_kinds());
        let text = json!({"cancel": false, "others": others, "share": share, "printers": list}).to_string();
        let (sealed, _) = super::super::seal::request(
            &Secret::new(),
            super::super::seal::Use::Pairing,
            Id::new(),
            Id::new(),
            text.as_bytes(),
        );
        assert!(sealed.len() <= super::super::MAX_PAIR_BODY, "{}", sealed.len());
    }

    #[test]
    fn a_printer_one_group_removed_comes_with_the_other_group() {
        let (mut a, mut b, mut c, mut d) = (Group::new(), Group::new(), Group::new(), Group::new());
        pair(&mut a, &mut c);
        a.remove(c.me);
        c.merge(a.me, &[a.removal(c.me).unwrap()]);
        pair(&mut b, &mut c);
        pair(&mut a, &mut d);
        pair(&mut a, &mut b);
        meet(&mut a, &mut d);
        assert_eq!(names(&d), all(&[&a, &b, &c, &d]));
        assert_eq!(names(&b), all(&[&a, &b, &c, &d]));
    }

    #[test]
    fn a_group_holds_sixteen() {
        let mut one = Group::new();
        for _ in 1..MAX_PRINTERS {
            let mut other = Group::new();
            assert!(!Group::too_many(&Group::joined(
                &list(&one),
                &list(&other),
                [one.me, other.me]
            )));
            pair(&mut one, &mut other);
        }
        let other = Group::new();
        assert!(Group::too_many(&Group::joined(
            &list(&one),
            &list(&other),
            [one.me, other.me]
        )));
        // Removals are forgotten only past far more than that, the oldest first.
        for _ in 0..80 {
            let mut other = Group::new();
            pair(&mut one, &mut other);
            one.remove(other.me);
        }
        assert_eq!(one.printers().count(), MAX_PRINTERS - 1);
        assert_eq!(one.members.len(), MAX_PRINTERS - 1 + MAX_REMOVED);
    }

    #[test]
    fn the_file_is_private_and_read_back() {
        let dir = folder("file");
        let mut first = book(&dir);
        let other = Id::new();
        first
            .change(|group| {
                let mut second = Group::new();
                second.me = other;
                pair(group, &mut second);
                group.set_share(Kind::Presets, false);
                group.dismiss(Id::new());
                let third = Group::new();
                pair(group, &mut third.clone());
                group.remove(third.me);
                group.run = 7;
                group.accepted = Some(Accepted {
                    id: Id::new(),
                    key: Secret::new(),
                    others: vec!["Smart 5".into()],
                    joined: Some(list(&second)),
                });
                let member = group.printer_mut(other).unwrap();
                member.address = Some(Ipv4Addr::new(192, 168, 1, 20));
                member.name = "Plus 5".into();
                member.seen = Some(1_766_822_400);
            })
            .unwrap();
        let path = dir.join("printers.json");
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(book(&dir).group().unwrap(), first.group().unwrap());
        assert_eq!(
            first.group().unwrap().public(other),
            Some(first.group().unwrap().printer(other).unwrap().public)
        );
        // The copy for the other services has no key.
        let public = std::fs::read_to_string(dir.join("group.json")).unwrap();
        assert!(public.contains(&other.to_string()) && public.contains("Plus 5"));
        let key = first.group().unwrap().keys(other)[0].text();
        assert!(!public.contains(&key) && std::fs::read_to_string(&path).unwrap().contains(&key));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_damaged_file_is_kept_aside_and_one_that_cant_be_saved_changes_nothing() {
        let dir = folder("damaged");
        let me = book(&dir).group().unwrap().me;
        for damage in ["", "{", "{\"id\": 5}", "[]"] {
            std::fs::write(dir.join("printers.json"), damage).unwrap();
            let mut opened = book(&dir);
            assert_ne!(opened.group().unwrap().me, me);
            assert_eq!(
                std::fs::read_to_string(dir.join("printers.json.damaged")).unwrap(),
                damage
            );
        }
        let mut opened = book(&dir);
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o500)).unwrap();
        let refused = opened.change(|group| group.set_share(Kind::Spools, false));
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        assert!(refused.unwrap_err().contains("couldn't be saved"));
        assert!(opened.group().unwrap().shares(Kind::Spools));
        opened.change(|group| group.set_share(Kind::Spools, false)).unwrap();
        assert!(!opened.group().unwrap().shares(Kind::Spools));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_key_that_works_comes_first_and_stays() {
        let (mut a, mut b) = (Group::new(), Group::new());
        pair(&mut a, &mut b);
        let first = a.keys(b.me)[0].clone();
        let made: Vec<Secret> = (0..6).map(|_| Secret::new()).collect();
        a.learn(b.me, made[0].clone());
        assert_eq!(a.keys(b.me), [made[0].clone(), first.clone()]);
        a.prefer(b.me, &first);
        assert_eq!(a.keys(b.me), [first, made[0].clone()]);
        for key in &made[1..] {
            a.learn(b.me, key.clone());
        }
        assert_eq!(a.keys(b.me).len(), MAX_KEYS);
        assert_eq!(a.keys(b.me)[0], made[5]);
        // One that isn't in the group any more is still told so.
        a.remove(b.me);
        assert_eq!(a.keys(b.me).len(), MAX_KEYS);
        b.leave(0);
        assert_eq!(b.keys(a.me).len(), 1);
        assert_eq!(b.public(a.me), Some(a.signer().public()));
    }

    #[test]
    fn slots_go_by_the_switch_of_spools_and_have_none_of_their_own() {
        let mut group = Group::new();
        assert!(group.shares(Kind::Slots));
        group.set_share(Kind::Spools, false);
        let read = group.read_back();
        assert!(!read.shares(Kind::Slots) && !read.shares(Kind::Spools) && read.shares(Kind::Presets));
        assert_eq!(group.json()["share"].as_object().unwrap().len(), 7);
        assert!(!Kind::switches().any(|kind| kind == Kind::Slots));
    }
}
