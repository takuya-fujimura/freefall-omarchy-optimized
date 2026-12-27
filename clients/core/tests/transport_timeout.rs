//! A brain that stops reading must not hang the client forever: a frame write
//! that cannot finish has to come back with a reason.

use std::net::TcpListener;
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use freefall_client_core::transport::{Transport, WsTransport};

#[test]
fn a_brain_that_stops_reading_ends_the_send_with_a_reason() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    thread::spawn(move || {
        let (stream, _) = listener.accept().unwrap();
        // Complete the handshake, then never read again: a wedged planner
        // holding the socket open.
        let mut ws = tungstenite::accept(stream).unwrap();
        thread::sleep(Duration::from_secs(30));
        let _ = ws.close(None);
    });

    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut t = WsTransport::connect_with(
            &format!("ws://127.0.0.1:{port}/v1/session"),
            Duration::from_secs(1),
            Duration::from_secs(1),
        )
        .expect("connect");
        let frame = vec![7u8; 256 * 1024];
        for _ in 0..200 {
            if let Err(e) = t.send_binary(frame.clone()) {
                let _ = tx.send(Some(e));
                return;
            }
        }
        let _ = tx.send(None);
    });

    match rx.recv_timeout(Duration::from_secs(15)) {
        Ok(Some(e)) => assert_eq!(e, "the brain stopped reading (write timed out)"),
        Ok(None) => panic!("200 frames of 256 KiB went out with no timeout at all"),
        Err(_) => panic!("send never returned: a brain that stopped reading hung the client"),
    }
}
