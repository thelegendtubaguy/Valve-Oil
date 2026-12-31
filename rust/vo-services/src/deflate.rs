//! Raw deflate at level 6, for the support bundle's zip and the Box flows' records.

use miniz_oxide::deflate::core::{
    compress, create_comp_flags_from_zip_params, CompressorOxide, TDEFLFlush, TDEFLStatus,
};

/// A compressor for one stream. It has 64 kB of its own, which a caller's stack would keep for as long as its thread
/// lives. This stays the only place that makes one, so the compiler builds it in the box.
#[inline(never)]
pub fn compressor() -> Box<CompressorOxide> {
    Box::new(CompressorOxide::new(create_comp_flags_from_zip_params(6, -15, 0)))
}

pub fn deflated(mut data: &[u8]) -> Vec<u8> {
    let mut compressor = compressor();
    let mut out = Vec::new();
    let mut buffer = vec![0u8; 4096];
    loop {
        let (status, used, produced) = compress(&mut compressor, data, &mut buffer, TDEFLFlush::Finish);
        out.extend_from_slice(&buffer[..produced]);
        data = &data[used..];
        match status {
            TDEFLStatus::Okay => {}
            _ => return out,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::deflated;

    #[test]
    fn data_inflates_back_to_what_it_was() {
        let long: Vec<u8> = (0..90_000u32).flat_map(|n| (n * 7919).to_le_bytes()).collect();
        for data in [&b""[..], b"{}", &long] {
            assert_eq!(miniz_oxide::inflate::decompress_to_vec(&deflated(data)).unwrap(), data);
        }
    }
}
