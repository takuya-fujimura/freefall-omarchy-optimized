//! Session transitions, serialized by the caller's state lock.
//!
//! | State | Event | Result |
//! | --- | --- | --- |
//! | Idle | Start | Running with a fresh ID |
//! | Active | Start | Busy, first admitted input wins |
//! | Running | RequestApproval | AwaitingApproval |
//! | AwaitingApproval | Approve | Running |
//! | Running or AwaitingApproval | Pause | Paused, discarding pending approval |
//! | Paused | Resume | Running |
//! | Running | Finish | Idle |
//! | Active | Abort | Idle |
//!
//! Active means any non-idle phase. Unlisted transitions are invalid.
//! Cancel or time out with Abort from any active phase.
//! A callback must retain its original ID. Stale or invalid events never
//! change state. Allocate one controller for the lifetime of the daemon.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Input {
    Speech,
    Text,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Id(u64);

impl Id {
    pub fn value(self) -> u64 {
        self.0
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    Running,
    AwaitingApproval,
    Paused,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Active {
    pub id: Id,
    pub input: Input,
    pub phase: Phase,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Event {
    RequestApproval,
    Approve,
    Pause,
    Resume,
    Finish,
    Abort,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    Busy,
    Exhausted,
    Stale,
    InvalidTransition,
}

#[derive(Default)]
pub struct Session {
    active: Option<Active>,
    last: Option<Id>,
}

impl Session {
    pub fn last_id(&self) -> Option<Id> {
        self.last
    }

    pub fn active(&self) -> Option<Active> {
        self.active
    }

    pub fn start(&mut self, input: Input) -> Result<Id, Error> {
        if self.active.is_some() {
            return Err(Error::Busy);
        }
        use std::sync::atomic::{AtomicU64, Ordering};
        static NEXT: AtomicU64 = AtomicU64::new(1);
        let id = Id(NEXT
            .try_update(Ordering::Relaxed, Ordering::Relaxed, |n| n.checked_add(1))
            .map_err(|_| Error::Exhausted)?);
        self.last = Some(id);
        self.active = Some(Active {
            id,
            input,
            phase: Phase::Running,
        });
        Ok(id)
    }

    pub fn apply(&mut self, id: Id, event: Event) -> Result<(), Error> {
        use Event::*;
        use Phase::*;
        let current = self.active.filter(|a| a.id == id).ok_or(Error::Stale)?;
        let phase = match (current.phase, event) {
            (Running, RequestApproval) => AwaitingApproval,
            (AwaitingApproval, Approve) | (Paused, Resume) => Running,
            (Running | AwaitingApproval, Pause) => Paused,
            (_, Abort) | (Running, Finish) => {
                self.active = None;
                return Ok(());
            }
            _ => return Err(Error::InvalidTransition),
        };
        self.active = Some(Active { phase, ..current });
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_input_wins_in_both_lock_orders() {
        for (first, second) in [(Input::Speech, Input::Text), (Input::Text, Input::Speech)] {
            let mut s = Session::default();
            let id = s.start(first).unwrap();
            assert_eq!(s.start(second), Err(Error::Busy));
            assert_eq!(
                s.active(),
                Some(Active {
                    id,
                    input: first,
                    phase: Phase::Running
                })
            );
        }
    }

    #[test]
    fn closed_sessions_cannot_change_their_successor() {
        for end in [Event::Abort, Event::Finish] {
            let mut s = Session::default();
            let old = s.start(Input::Speech).unwrap();
            s.apply(old, end).unwrap();
            assert_eq!(s.apply(old, Event::Resume), Err(Error::Stale));
            assert_eq!(s.active(), None);
            let mut next = Session::default();
            let id = next.start(Input::Text).unwrap();
            next.apply(id, Event::RequestApproval).unwrap();
            let before = next.active();
            assert_eq!(next.apply(old, Event::Approve), Err(Error::Stale));
            assert_eq!(next.apply(id, Event::Resume), Err(Error::InvalidTransition));
            assert_eq!(next.active(), before);
            next.apply(id, Event::Abort).unwrap();
        }
    }
}
