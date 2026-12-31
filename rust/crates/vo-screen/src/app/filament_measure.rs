//! The app's side of Settings → Calibration → Filament (`screens::filament_measure`).

use super::{App, Req};
use crate::data::commands::Call;
use crate::screens::filament_measure::{self, Act};
use crate::screens::Dialog;
use serde_json::json;

impl App {
    pub(super) fn filament_measure_act(&mut self, act: Act) {
        self.dirty = true;
        let view = &mut self.view.settings.filament_measure;
        match act {
            Act::Open => view.open = filament_measure::available(&self.state),
            Act::Step(up) => filament_measure::step(&self.state, view, up),
            Act::Ask(ask) if filament_measure::call(&self.state, view, ask).is_some() => {
                self.view.dialog = Some(Dialog::FilamentMeasure(ask));
            }
            Act::Ask(_) => {}
            Act::Confirm(ask) => {
                self.view.dialog = None;
                if let Some(call) = filament_measure::call(&self.state, view, ask) {
                    view.stopping = false;
                    self.request(call.method, call.params, Req::Action);
                }
            }
            // A command would wait for the measurement to end, since it holds Klipper's G-code queue.
            Act::Stop if filament_measure::running(&self.state) => {
                view.stopping = true;
                self.view.print.skipping = true;
                let call = Call { method: "printer.vo_pressure_curve.stop", params: json!({}) };
                self.request(call.method, call.params, Req::Action);
            }
            Act::Stop => {}
        }
    }
}
