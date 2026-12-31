//! Whether the loaded spools hold enough for the running print and every queued one, for the short spool warning: VO
//! UI's `state/spool-needs.ts`, and both run its `spool-needs.cases.json`. The prints are worked through in order, so
//! two of them can't both count one spool. Klipper says which slots a print goes on to by itself at a runout.

use super::job::FileMeta;
use std::collections::BTreeMap;

/// What's left on each slot's spool where it's known, and the slots that take over from each.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Spools {
    pub left: BTreeMap<usize, f64>,
    pub takes_over: BTreeMap<usize, Vec<usize>>,
}

/// Prints of one file: the grams one copy takes from each slot, None where the file doesn't say.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Need {
    pub copies: u32,
    pub grams: BTreeMap<usize, Option<f64>>,
}

/// A slot whose spools end before the last copy does.
#[derive(Clone, Debug, PartialEq)]
pub struct Short {
    pub slot: usize,
    /// The slot and those that take over from it, all with a known weight.
    pub spools: Vec<usize>,
    /// Grams on `spools` now, all prints ahead still to come.
    pub left: f64,
    /// Grams the running print and the prints ahead still take from `spools`.
    pub ahead: f64,
    /// Grams every copy takes.
    pub need: f64,
    /// How many copies there is enough for.
    pub enough: u32,
}

/// A slot whose own spool ends before the first copy does, and the slot the print then goes on to by itself.
#[derive(Clone, Debug, PartialEq)]
pub struct Takeover {
    pub slot: usize,
    pub to: usize,
    pub left: f64,
    pub need: f64,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Needs {
    pub short: Vec<Short>,
    pub takeovers: Vec<Takeover>,
}

/// Below this many grams nothing is said, as a weight is never that exact.
const EXACT: f64 = 0.5;

/// What each of `needs` is short of, in the order they print, the running print first with what it still needs. Nothing
/// is said about a slot when a spool it would use has no known weight, or a print ahead takes an unknown amount from it.
pub fn spool_needs(spools: &Spools, needs: &[Need]) -> Vec<Needs> {
    let mut now: BTreeMap<usize, Option<f64>> = spools.left.iter().map(|(slot, left)| (*slot, Some(*left))).collect();
    // What prints ahead wanted from a slot's spools and won't find on them.
    let mut owed: BTreeMap<usize, f64> = BTreeMap::new();
    let has = |now: &BTreeMap<usize, Option<f64>>, slot: usize| now.get(&slot).copied().flatten();
    needs
        .iter()
        .map(|need| {
            let mut result = Needs::default();
            for (&slot, &one) in &need.grams {
                let mut chain = vec![slot];
                chain.extend(spools.takes_over.get(&slot).into_iter().flatten());
                let Some(one) = one else {
                    // Nobody knows what is left on them after this print.
                    for s in chain {
                        now.insert(s, None);
                    }
                    continue;
                };
                if one <= 0.0 {
                    continue;
                }
                if let (Some(own), Some(&to)) = (has(&now, slot), chain.get(1)) {
                    if own + EXACT < one {
                        result.takeovers.push(Takeover { slot, to, left: own, need: one });
                    }
                }
                let all = one * need.copies as f64;
                let mut rest = all;
                for &s in &chain {
                    if rest <= 0.0 {
                        break;
                    }
                    let Some(there) = has(&now, s) else {
                        // A spool without a known weight takes the rest, and may be used up.
                        now.insert(s, None);
                        rest = -1.0;
                        break;
                    };
                    let take = there.min(rest);
                    now.insert(s, Some(there - take));
                    rest -= take;
                }
                if rest <= EXACT {
                    continue;
                }
                let left: f64 = chain.iter().filter_map(|s| spools.left.get(s)).sum();
                let had = all - rest;
                let missing: f64 = chain.iter().filter_map(|s| owed.get(s)).sum();
                result.short.push(Short {
                    slot,
                    spools: chain,
                    left,
                    ahead: left - had + missing,
                    need: all,
                    enough: ((had + EXACT) / one).floor() as u32,
                });
                *owed.entry(slot).or_default() += rest;
            }
            result
        })
        .collect()
}

/// `gramsBySlot`: the grams one copy takes from each slot, from the file's weight for each tool, or its whole weight when
/// one tool prints all of it. Tools that share a slot add up. A tool without a slot is left out.
pub fn grams_by_slot(meta: Option<&FileMeta>, slots: &BTreeMap<u32, Option<usize>>) -> BTreeMap<usize, Option<f64>> {
    let mut out: BTreeMap<usize, Option<f64>> = BTreeMap::new();
    for (tool, slot) in slots {
        let Some(slot) = slot else { continue };
        let one = meta.and_then(|m| {
            let listed = m.filament_weights.get(*tool as usize).copied().flatten();
            listed.or_else(|| m.filament_weight_total.filter(|_| slots.len() == 1))
        });
        let sum = out.get(slot).copied().unwrap_or(Some(0.0));
        out.insert(*slot, one.zip(sum).map(|(one, sum)| one + sum));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn grams(v: &Value) -> BTreeMap<usize, Option<f64>> {
        v.as_object().unwrap().iter().map(|(slot, g)| (slot.parse().unwrap(), g.as_f64())).collect()
    }

    fn slots(v: &Value) -> Vec<usize> {
        v.as_array().unwrap().iter().map(|n| n.as_u64().unwrap() as usize).collect()
    }

    #[test]
    fn vo_uis_cases() {
        let cases: Value =
            serde_json::from_str(include_str!("../../../../../ui/src/state/spool-needs.cases.json")).unwrap();
        for case in cases.as_array().unwrap() {
            let spools = Spools {
                left: grams(&case["left"]).into_iter().filter_map(|(slot, g)| Some((slot, g?))).collect(),
                takes_over: case["takes_over"]
                    .as_object()
                    .unwrap()
                    .iter()
                    .map(|(slot, to)| (slot.parse().unwrap(), slots(to)))
                    .collect(),
            };
            let needs: Vec<Need> = case["needs"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| Need { copies: n["copies"].as_u64().unwrap() as u32, grams: grams(&n["grams"]) })
                .collect();
            let index = |v: &Value, key: &str| v[key].as_u64().unwrap() as usize;
            let number = |v: &Value, key: &str| v[key].as_f64().unwrap();
            let expected: Vec<Needs> = case["results"]
                .as_array()
                .unwrap()
                .iter()
                .map(|r| Needs {
                    short: r["short"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|s| Short {
                            slot: index(s, "slot"),
                            spools: slots(&s["spools"]),
                            left: number(s, "left"),
                            ahead: number(s, "ahead"),
                            need: number(s, "need"),
                            enough: index(s, "enough") as u32,
                        })
                        .collect(),
                    takeovers: r["takeovers"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|t| Takeover {
                            slot: index(t, "slot"),
                            to: index(t, "to"),
                            left: number(t, "left"),
                            need: number(t, "need"),
                        })
                        .collect(),
                })
                .collect();
            assert_eq!(spool_needs(&spools, &needs), expected, "{}", case["name"]);
        }
    }

    #[test]
    fn a_files_weight_by_slot() {
        let meta = |v: Value| FileMeta::parse("a.gcode", &v);
        let several = meta(serde_json::json!({"filament_weights": [30, 6, 5], "filament_weight_total": 41}));
        let one = meta(serde_json::json!({"filament_weight_total": 36}));
        let slots = |pairs: &[(u32, Option<usize>)]| pairs.iter().copied().collect::<BTreeMap<_, _>>();
        let grams = |pairs: &[(usize, Option<f64>)]| pairs.iter().copied().collect::<BTreeMap<_, _>>();
        let shared = grams_by_slot(Some(&several), &slots(&[(0, Some(1)), (1, Some(2)), (2, Some(1))]));
        assert_eq!(shared, grams(&[(1, Some(35.0)), (2, Some(6.0))]));
        assert_eq!(grams_by_slot(Some(&one), &slots(&[(1, Some(4))])), grams(&[(4, Some(36.0))]));
        let unknown = grams_by_slot(Some(&one), &slots(&[(0, Some(4)), (1, Some(5))]));
        assert_eq!(unknown, grams(&[(4, None), (5, None)]));
        assert_eq!(grams_by_slot(Some(&several), &slots(&[(0, None), (1, Some(2))])), grams(&[(2, Some(6.0))]));
    }
}
