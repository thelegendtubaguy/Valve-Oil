//! The RFID tags on filament spools, from a reader's exchanges to what the tag says, and back to a tag that is written.
//!
//! `card.rs` walks a tag at any reader. `slot.rs` reads a QIDI Box slot's tag while its spool turns. `layout.rs` has
//! the layouts, with `json.rs` for OpenSpool's, and `crypto.rs` the keys. `link.rs` runs the walk on the serial thread
//! or for a caller, and has the C interface.

mod card;
mod crypto;
mod ident;
mod json;
pub(crate) mod layout;
pub mod link;
pub(crate) mod slot;
pub(crate) mod text;

#[cfg(test)]
mod tests;
