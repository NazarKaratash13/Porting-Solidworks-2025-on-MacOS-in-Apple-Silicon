//! Files in the run root (C:\DisplaySweep in the prefix) by which a run is paused, continued or
//! stopped while it goes, by `display-sweep pause|resume|stop` or by hand.

/// Its presence asks the walk to stand still.
pub const PAUSE: &str = "pause";
/// Its presence asks the walk to finish: close its test documents and put the settings back.
pub const STOP: &str = "stop";
/// Written by the walk while it stands still.
pub const PAUSED: &str = "paused";
