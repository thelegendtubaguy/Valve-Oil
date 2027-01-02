//! When the nozzle goes off after a filament load or unload that failed with no print running and left it hot.

/// How long it stays hot, and how soon to look again when a command runs at the end of that, in seconds.
const LEFT: f64 = 300.;
const AGAIN: f64 = 10.;
const NEVER: f64 = -1.;

/// How many seconds from now to look again, as a load or unload `has_failed` or that time is up, 0 to turn the nozzle
/// off, or -1 to leave it as it is.
///
/// `sets_since` counts how often anything set the nozzle's target since a load or unload last did, which makes the heat
/// someone else's, and is negative when none did. A load or unload may run, or wait for the operator's filament. A print
/// counts while it runs or is paused. A command that runs may be using the heat, or about to set it.
#[unsafe(no_mangle)]
pub extern "C" fn vo_box_heat_left(
    has_failed: i32,
    sets_since: i64,
    target: f64,
    flow_runs: i32,
    flow_waits: i32,
    prints: i32,
    command_runs: i32,
) -> f64 {
    let is_left = sets_since == 0 && target > 0. && flow_runs == 0 && flow_waits == 0 && prints == 0;
    match (is_left, has_failed != 0, command_runs != 0) {
        (false, ..) => NEVER,
        (_, true, _) => LEFT,
        (_, _, true) => AGAIN,
        _ => 0.,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn heat_a_failed_load_left_goes_off_after_five_minutes() {
        assert_eq!(vo_box_heat_left(1, 0, 240., 0, 0, 0, 1), 300.);
        assert_eq!(vo_box_heat_left(0, 0, 240., 0, 0, 0, 0), 0.);
        assert_eq!(vo_box_heat_left(0, 0, 240., 0, 0, 0, 1), 10.);
    }

    #[test]
    fn other_heat_stays() {
        for (has_failed, command_runs) in [(0, 0), (0, 1), (1, 1)] {
            for (sets, target, runs, waits, prints) in [
                (1, 240., 0, 0, 0),
                (-1, 240., 0, 0, 0),
                (0, 0., 0, 0, 0),
                (0, f64::NAN, 0, 0, 0),
                (0, 240., 1, 0, 0),
                (0, 240., 0, 1, 0),
                (0, 240., 0, 0, 1),
            ] {
                assert_eq!(
                    vo_box_heat_left(has_failed, sets, target, runs, waits, prints, command_runs),
                    -1.
                );
            }
        }
    }
}
