// This file is part of Valve Oil and a port of parts of klipper-phase-correction
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7),
// Copyright (C) tetsu97, which follows parts of Prusa Research's Buddy firmware.
// It may be distributed under the terms of the GNU GPLv3 license.

//! `vo-services phase-correction start <session-dir>` and `next <session-dir> <capture>`: phase correction's
//! measurement planning and analysis for Valve Oil's Klipper module (`installer/klipper/extras/phase_correction.py`),
//! which makes each run this asks for and records it to a capture. `README.md` describes the files and actions.

mod calibrate;
mod check;
mod lockin;
mod metrics;
mod models;
pub(crate) mod num;
mod plan;
mod profiles;
mod report;
mod session;
mod setup;
mod verify;

#[cfg(test)]
mod reference;

pub fn main(args: &[String]) -> u8 {
    crate::tuning::main(args, "phase-correction", session::start, session::next)
}
