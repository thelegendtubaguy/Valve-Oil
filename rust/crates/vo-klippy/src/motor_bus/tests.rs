use super::*;

const X: u32 = 1;
const Y: u32 = 3;

struct Memory(Vec<u64>);

impl Memory {
    fn new() -> Self {
        let mut memory = vec![u64::MAX; vo_mbus_bytes().div_ceil(8)];
        // SAFETY: room for a bus.
        assert_eq!(unsafe { vo_mbus_init(memory.as_mut_ptr().cast(), memory.len() * 8) }, 0);
        let mut bus = Self(memory);
        assert_eq!(bus.register(X), 0);
        assert_eq!(bus.register(Y), 0);
        bus
    }

    fn state(&mut self) -> *mut c_void {
        self.0.as_mut_ptr().cast()
    }

    fn register(&mut self, address: u32) -> i32 {
        // SAFETY: set up.
        unsafe { vo_mbus_register(self.state(), address) }
    }

    fn add(&mut self, frame: &[u8]) -> i32 {
        // SAFETY: set up, and the slice's own length.
        unsafe { vo_mbus_add(self.state(), frame.as_ptr(), frame.len(), 1) }
    }

    fn next(&mut self, now: f64) -> Step {
        let mut step = Step {
            unanswered: 9,
            len: 9,
            data: [9; MAX_FRAME],
            wait: 9.0,
        };
        // SAFETY: set up.
        assert_eq!(unsafe { vo_mbus_next(self.state(), now, &mut step) }, 0);
        step
    }

    /// The function code sent at `now`, or None.
    fn sent(&mut self, now: f64) -> Option<(u8, u8)> {
        let step = self.next(now);
        (step.len != 0).then(|| (step.data[1], step.data[2]))
    }

    fn hear(&mut self, frame: &[u8]) -> (i32, u32, u32) {
        self.hear_at(0.0, frame)
    }

    fn hear_at(&mut self, now: f64, frame: &[u8]) -> (i32, u32, u32) {
        let mut heard = Heard {
            kind: 0,
            address: 9,
            ends: 9,
        };
        // SAFETY: set up.
        assert_eq!(
            unsafe { vo_mbus_hear(self.state(), now, frame.as_ptr(), frame.len(), &mut heard) },
            0
        );
        (heard.kind, heard.address, heard.ends)
    }
}

fn request(address: u32, function: u32, data: &[u8]) -> Vec<u8> {
    let mut frame = [0; MAX_FRAME];
    // SAFETY: the slice's own length, and room for a frame.
    let len = unsafe { vo_mbus_frame(address, function, data.as_ptr(), data.len(), frame.as_mut_ptr()) };
    frame[..usize::try_from(len).expect("a frame")].to_vec()
}

fn reply(address: u32, content: &[u8]) -> Vec<u8> {
    let mut frame = vec![REPLY, address as u8];
    frame.extend(content);
    frame.push(sum(&frame));
    frame
}

#[test]
fn frames_are_the_ones_qidis_module_sends() {
    assert_eq!(request(1, 0x83, &[0x05, 0xdc, 0]), [0xfa, 1, 0x83, 0x05, 0xdc, 0, 0x5f]);
    assert_eq!(request(1, 0x51, &[1, 0x90, 4]), [0xfa, 1, 0x51, 1, 0x90, 4, 0xe1]);
    assert_eq!(request(3, 0x50, &[3]), [0xfa, 3, 0x50, 3, 0x50]);
    for (address, function, len) in [(256, 1, 0), (1, 256, 0), (1, 1, MAX_FRAME - 3)] {
        let mut frame = [0; MAX_FRAME];
        let data = [0; MAX_FRAME];
        // SAFETY: as above.
        let made = unsafe { vo_mbus_frame(address, function, data.as_ptr(), len, frame.as_mut_ptr()) };
        assert_eq!(made, VO_MBUS_ERR_FRAME);
    }
}

#[test]
fn one_request_is_out_at_a_time() {
    let mut bus = Memory::new();
    let first = bus.add(&request(X, 0x37, &[]));
    let second = bus.add(&request(Y, 0x39, &[]));
    assert_eq!((first, second), (1, 2));
    assert_eq!(bus.sent(10.0), Some((1, 0x37)));
    let waits = bus.next(10.1);
    assert_eq!((waits.len, waits.unanswered), (0, 0));
    assert!((waits.wait - 0.4).abs() < 1e-9);
    assert_eq!(bus.hear(&reply(X, &[0x37, 1])), (VO_MBUS_REPLY, X, 1));
    assert_eq!(bus.sent(10.2), Some((3, 0x39)));
    assert_eq!(bus.hear(&reply(Y, &[0x39, 0, 0, 0, 5])), (VO_MBUS_REPLY, Y, 2));
    assert_eq!(bus.next(10.3).wait, -1.0);
}

#[test]
fn silence_ends_a_request_and_says_so() {
    let mut bus = Memory::new();
    bus.add(&request(X, 0x37, &[]));
    bus.add(&request(X, 0x40, &[]));
    assert_eq!(bus.sent(0.0), Some((1, 0x37)));
    assert_eq!(bus.sent(0.499), None);
    let step = bus.next(0.5);
    assert_eq!((step.unanswered, step.len, step.data[2]), (1, 4, 0x40));
    let step = bus.next(1.0);
    assert_eq!((step.unanswered, step.len, step.wait), (2, 0, -1.0));
}

#[test]
fn only_its_own_answer_ends_a_request() {
    let mut bus = Memory::new();
    bus.add(&request(X, 0x37, &[]));
    bus.next(0.0);
    // Y's, a late one of X's, what X says unasked as it trips, and an address no driver has
    assert_eq!(bus.hear(&reply(Y, &[0x37, 1])), (VO_MBUS_REPLY, Y, 0));
    assert_eq!(bus.hear(&reply(X, &[0x39, 0, 0, 0, 5])), (VO_MBUS_REPLY, X, 0));
    assert_eq!(bus.hear(&reply(X, &[0x35, 1])), (VO_MBUS_REPLY, X, 0));
    assert_eq!(bus.hear(&reply(7, &[0x37, 1])), (VO_MBUS_STRANGER, 7, 0));
    assert_eq!(bus.sent(0.1), None);
    assert_eq!(bus.hear(&reply(X, &[0x37, 1])), (VO_MBUS_REPLY, X, 1));
}

#[test]
fn a_read_of_a_setting_is_answered_by_the_settings_name() {
    let mut bus = Memory::new();
    bus.add(&request(X, 0, &[0x83]));
    bus.next(0.0);
    assert_eq!(bus.hear(&reply(X, &[0x83, 5, 0xdc])), (VO_MBUS_REPLY, X, 1));
}

#[test]
fn a_damaged_reply_reaches_nobody_and_leaves_its_request_a_moment() {
    let good = reply(X, &[0x37, 6]);
    for cut in 0..good.len() {
        let mut bus = Memory::new();
        bus.add(&request(X, 0x37, &[]));
        bus.next(0.0);
        assert_eq!(bus.hear_at(0.01, &good[..cut]), (VO_MBUS_DAMAGED, 0, 0), "{cut} bytes");
        // Noise again and again keeps nothing waiting longer
        assert_eq!(bus.hear_at(0.1, &good[..cut]), (VO_MBUS_DAMAGED, 0, 0));
        assert_eq!(bus.next(0.1).unanswered, 0);
        if cut == 0 {
            assert_eq!(
                bus.hear_at(0.1, &good),
                (VO_MBUS_REPLY, X, 1),
                "the real one after noise"
            );
        } else {
            assert_eq!(bus.next(0.1101).unanswered, 1);
        }
    }
    for byte in 0..good.len() {
        for bit in 0..8 {
            let mut bad = good.clone();
            bad[byte] ^= 1 << bit;
            let mut bus = Memory::new();
            assert_eq!(bus.hear(&bad), (VO_MBUS_DAMAGED, 0, 0), "byte {byte} bit {bit}");
        }
    }
}

#[test]
fn nothing_that_harms_a_driver_or_isnt_whole_is_sent() {
    let mut bus = Memory::new();
    for address in [0, X, Y] {
        for function in [0x50, 0x61, 0xa6] {
            assert_eq!(bus.add(&request(address, function, &[1])), VO_MBUS_ERR_HARM);
        }
        for function in [0x3f, 0x8a, 0xe1] {
            assert_eq!(bus.add(&request(address, function, &[])), VO_MBUS_ERR_HARM);
            assert_eq!(bus.add(&request(address, function, &[2, 0])), VO_MBUS_ERR_HARM);
        }
    }
    assert!(bus.add(&request(X, 0x50, &[3])) > 0);
    bus.next(0.0);
    let good = request(X, 0x37, &[]);
    for cut in 0..good.len() {
        assert_eq!(bus.add(&good[..cut]), VO_MBUS_ERR_FRAME);
    }
    assert_eq!(bus.add(&reply(X, &[0x37, 1])), VO_MBUS_ERR_FRAME);
    assert_eq!(bus.add(&[good.clone(), vec![0]].concat()), VO_MBUS_ERR_FRAME);
}

#[test]
fn a_full_queue_refuses_and_goes_on() {
    let mut bus = Memory::new();
    for _ in 0..QUEUE {
        assert!(bus.add(&request(X, 0x37, &[])) > 0);
    }
    assert_eq!(bus.add(&request(X, 0x37, &[])), VO_MBUS_ERR_FULL);
    let mut sent = 0;
    for tick in 0.. {
        if bus.next(f64::from(tick)).len == 0 {
            break;
        }
        sent += 1;
    }
    assert_eq!(sent, QUEUE);
    assert!(bus.add(&request(Y, 0x37, &[])) > 0);
    assert_eq!(bus.sent(1e6), Some((3, 0x37)));
}

#[test]
fn a_stop_drops_everything() {
    let mut bus = Memory::new();
    bus.add(&request(X, 0x37, &[]));
    bus.add(&request(Y, 0x37, &[]));
    bus.next(0.0);
    // SAFETY: set up.
    unsafe { vo_mbus_stop(bus.state()) };
    let step = bus.next(9.0);
    assert_eq!((step.len, step.unanswered, step.wait), (0, 0, -1.0));
    assert_eq!(bus.add(&request(X, 0x37, &[])), 0);
    assert_eq!(bus.hear(&reply(X, &[0x37, 1])), (VO_MBUS_REPLY, X, 0));
}

#[test]
fn addresses_are_checked() {
    let mut bus = Memory::new();
    assert_eq!(bus.register(0), VO_MBUS_ERR_ADDRESS);
    assert_eq!(bus.register(255), VO_MBUS_ERR_ADDRESS);
    assert_eq!(bus.register(X), VO_MBUS_ERR_TAKEN);
    assert_eq!(
        (bus.register(4), bus.register(5), bus.register(6)),
        (0, 0, VO_MBUS_ERR_ADDRESS)
    );
}

#[test]
fn memory_that_isnt_a_bus_is_refused() {
    let mut small = vec![0u64; vo_mbus_bytes() / 8 - 1];
    let mut step = Step {
        unanswered: 0,
        len: 0,
        data: [0; MAX_FRAME],
        wait: 0.0,
    };
    // SAFETY: the sizes given are the memory's.
    unsafe {
        assert_eq!(
            vo_mbus_init(small.as_mut_ptr().cast(), small.len() * 8),
            VO_MBUS_ERR_CALL
        );
        assert_eq!(vo_mbus_init(core::ptr::null_mut(), 1 << 20), VO_MBUS_ERR_CALL);
        assert_eq!(
            vo_mbus_next(small.as_mut_ptr().cast(), 0.0, &mut step),
            VO_MBUS_ERR_CALL
        );
        assert_eq!(
            vo_mbus_add(core::ptr::null_mut(), [0u8; 4].as_ptr(), 4, 1),
            VO_MBUS_ERR_CALL
        );
        assert!(!CStr::from_ptr(vo_mbus_message(VO_MBUS_ERR_HARM)).is_empty());
    }
}
