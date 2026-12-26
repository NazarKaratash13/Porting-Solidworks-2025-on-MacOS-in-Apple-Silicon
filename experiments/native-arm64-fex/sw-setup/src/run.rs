//! Starting other programs and waiting for them, so that a cancel and a time limit are noticed.
use crate::fail::{other, At, Fail, Result};
use crate::stop;
use std::os::fd::AsFd;
use std::os::unix::process::ExitStatusExt;
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::time::{Duration, Instant};

/// The exit status, or the negative number of the signal that ended the program.
pub fn code(status: ExitStatus) -> i32 {
    status
        .code()
        .unwrap_or_else(|| -status.signal().unwrap_or(0))
}

/// Standard error of this process for a program's output: standard output carries only our messages.
pub fn to_stderr() -> Result<Stdio> {
    Ok(std::io::stderr().as_fd().try_clone_to_owned()?.into())
}

pub fn spawn(command: &mut Command) -> Result<Child> {
    let program = Path::new(command.get_program()).to_path_buf();
    command.spawn().at(&program)
}

/// Waits for a child. It goes on running after a cancel or a time limit.
pub fn wait(child: &mut Child, what: &str, limit: Option<Duration>) -> Result<ExitStatus> {
    let start = Instant::now();
    let mut pause = Duration::from_millis(1);
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(status);
        }
        stop::check()?;
        if limit.is_some_and(|limit| start.elapsed() >= limit) {
            return Err(Fail::Timeout(format!(
                "{what} timed out after {} seconds",
                start.elapsed().as_secs()
            )));
        }
        std::thread::sleep(pause);
        // Installers run for an hour: look less often after the first moments.
        pause = (pause * 2).min(Duration::from_millis(100));
    }
}

/// Runs a program to its end; a cancel or a time limit kills it.
pub fn run(command: &mut Command, limit: Option<Duration>) -> Result<ExitStatus> {
    let what = command.get_program().to_string_lossy().into_owned();
    let mut child = spawn(command)?;
    wait(&mut child, &what, limit).inspect_err(|error| {
        if matches!(error, Fail::Cancelled) {
            // It may have been told to stop as well, and end by itself.
            let end = Instant::now() + Duration::from_millis(250);
            while Instant::now() < end && matches!(child.try_wait(), Ok(None)) {
                std::thread::sleep(Duration::from_millis(5));
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    })
}

/// `run` of a program that has to succeed.
pub fn checked(command: &mut Command, limit: Option<Duration>) -> Result<()> {
    let status = run(command, limit)?;
    if status.success() {
        return Ok(());
    }
    other(format!(
        "{} returned status {}",
        command.get_program().to_string_lossy(),
        code(status)
    ))
}
