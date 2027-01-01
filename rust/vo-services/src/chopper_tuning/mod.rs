// This file is part of Valve Oil. The analysis ports parts of chopper-autotune
// (https://github.com/anton-vinogradov/chopper-autotune, b569440cba6c5b975436d9fe27467b4ab4621a7b, v0.3.0),
// Copyright (C) Anton Vinogradov, under the MIT license (THIRD_PARTY_NOTICES.md).
// This file may be distributed under the terms of the GNU GPLv3 license.

//! `vo-services chopper-tuning start <session-dir>` and `next <session-dir> <capture>`: chopper tuning's run planning
//! and scoring for Valve Oil's Klipper module (`installer/klipper/extras/chopper_tuning.py`), which makes each run this
//! asks for and records it to a capture. `README.md` describes the files and actions.

mod engine;
mod metrics;
mod peaks;
mod plan;
mod report;
mod search;
mod session;
mod setup;
mod tmc;
mod verify;

#[cfg(test)]
mod reference;

pub fn main(args: &[String]) -> u8 {
    crate::tuning::main(args, "chopper-tuning", session::start, session::next)
}
