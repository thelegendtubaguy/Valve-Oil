//! Print statistics on their way through a group.

use serde_json::{json, Value};

use super::super::upkeep::Job;
use super::super::Kind;
use super::{seeds, World, REACHES};
use vo_common::{clock, lock};

/// From the end of a print until every page has it.
const COUNTS: u64 = 120;

/// Let Moonraker have prints of an hour that ended now.
fn add_jobs(world: &World, number: usize, count: usize) {
    let now = clock::unix() as u64;
    let job = json!({"start_time": now - 3600, "end_time": now, "print_duration": 3600, "filament_used": 1000,
                     "status": "completed", "metadata": {}});
    let mut history = world.wires.history.lock().unwrap();
    let jobs = history.entry(world.printers[number].address).or_default();
    jobs.extend(std::iter::repeat_n(job, count));
}

/// A print of an hour ends.
fn print(world: &World, number: usize) {
    world.service(number).own.set_state("printing");
    world.pass(15);
    add_jobs(world, number, 1);
    world.service(number).own.set_state("idle");
}

/// The hours of each printer on a printer's page, None for one that gave nothing.
fn hours(world: &World, number: usize) -> Vec<Option<u64>> {
    let answer = world.service(number).stats.json();
    let given = answer["printers"].as_array().unwrap();
    let of = |id: String| {
        let days = given.iter().find(|given| given["id"] == id)?["days"].as_str()?;
        let seconds: u64 = days
            .split(';')
            .filter_map(|day| day.split(',').nth(1)?.parse::<u64>().ok())
            .sum();
        Some((seconds as f64 / 3600.0).round() as u64)
    };
    world
        .printers
        .iter()
        .map(|printer| of(printer.id.to_string()))
        .collect()
}

/// Every printer that is on comes to show these hours.
fn all_show(world: &World, expected: &[Option<u64>]) {
    let shown = |world: &World| world.on().iter().all(|number| hours(world, *number) == expected);
    let on: Vec<_> = world.on();
    assert!(
        world.until(COUNTS, shown).0,
        "{on:?} show {:?}, not {expected:?}",
        on.iter().map(|number| hours(world, *number)).collect::<Vec<_>>()
    );
}

fn stats_text(world: &World, number: usize) -> Value {
    world.service(number).state()["stats"].clone()
}

#[test]
fn the_history_is_read_when_nothing_prints_and_told_only_when_it_differs() {
    let world = World::new("stats-read", 2, 1);
    world.all_agree(REACHES);
    let own = &world.service(0).own;
    // Moonraker doesn't have it yet, and then a print is paused.
    own.set_state("idle");
    world.pass(60);
    own.set_state("paused");
    add_jobs(&world, 0, 120);
    world.pass(60);
    world.service(0).run(&Job::History);
    assert_eq!(hours(&world, 0), [None, None]);
    own.set_state("idle");
    all_show(&world, &[Some(120), None]);
    world.pass(60);
    let before = [0, 1].map(|number| stats_text(&world, number));
    world.service(0).run(&Job::History);
    world.pass(60);
    assert_eq!([0, 1].map(|number| stats_text(&world, number)), before);
    print(&world, 0);
    all_show(&world, &[Some(121), None]);
    assert!(stats_text(&world, 0) != before[0] && stats_text(&world, 1) != before[1]);
}

#[test]
fn a_printer_that_was_off_hears_of_a_print_from_a_third() {
    seeds(|seed| {
        let mut world = World::new("stats-off", 3, seed);
        world.all_agree(REACHES);
        print(&world, 0);
        all_show(&world, &[Some(1), None, None]);
        world.stop(2);
        print(&world, 0);
        all_show(&world, &[Some(2), None, None]);
        world.stop(0);
        world.start(2);
        all_show(&world, &[Some(2), None, None]);
    });
}

#[test]
fn news_of_a_large_groups_logs_leaves_what_was_asked_of_the_statistics() {
    seeds(|seed| {
        let mut world = World::new("stats-large", 5, seed);
        *world.wires.loses.lock().unwrap() = 0;
        world.all_agree(REACHES);
        print(&world, 0);
        world.pass(5 * 60);
        // In a group of this size only the minute's question tells how far these go.
        let known = |world: &World| -> Vec<usize> {
            let of = |number: usize| {
                let inner = lock(&world.service(number).inner);
                let peers = inner.peers.values();
                peers.filter(|peer| peer.told.heads.contains_key(&Kind::Stats)).count()
            };
            (0..5).map(of).collect()
        };
        let before = known(&world);
        assert!(before.iter().all(|count| *count >= 3), "{before:?}");
        // Spools are charged, which is news of the logs from every printer.
        for number in 0..5 {
            let item = world.change(number);
            world.reaches_all(item);
            assert_eq!(known(&world), before);
        }
        let hours: Vec<_> = (0..5).map(|number| hours(&world, number)[0]).collect();
        assert_eq!(hours, [Some(1); 5]);
    });
}

#[test]
fn a_printer_that_lost_its_file_gets_it_back_and_goes_on() {
    seeds(|seed| {
        let mut world = World::new("stats-lost", 3, seed);
        world.all_agree(REACHES);
        for number in 0..2 {
            print(&world, number);
        }
        all_show(&world, &[Some(1), Some(1), None]);
        world.stop(0);
        std::fs::write(world.printers[0].folder.join("print-stats.json"), "{\"runs\"").unwrap();
        world.start(0);
        // Before its own Moonraker answers.
        all_show(&world, &[Some(1), Some(1), None]);
        print(&world, 0);
        all_show(&world, &[Some(2), Some(1), None]);
    });
}
