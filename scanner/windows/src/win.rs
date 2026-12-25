//! Minimal raw volume access through kernel32, declared by hand to avoid dependencies.

use std::ffi::c_void;
use std::io;

type Handle = *mut c_void;
const INVALID_HANDLE_VALUE: Handle = -1isize as Handle;
const GENERIC_READ: u32 = 0x8000_0000;
const FILE_SHARE_READ: u32 = 1;
const FILE_SHARE_WRITE: u32 = 2;
const OPEN_EXISTING: u32 = 3;
const FILE_BEGIN: u32 = 0;

#[link(name = "kernel32")]
extern "system" {
    fn CreateFileW(
        name: *const u16,
        access: u32,
        share: u32,
        sec: *mut c_void,
        disposition: u32,
        flags: u32,
        template: Handle,
    ) -> Handle;
    fn ReadFile(h: Handle, buf: *mut u8, len: u32, read: *mut u32, overlapped: *mut c_void) -> i32;
    fn SetFilePointerEx(h: Handle, dist: i64, new_pos: *mut i64, method: u32) -> i32;
    fn CloseHandle(h: Handle) -> i32;
}

pub struct Volume {
    h: Handle,
}

impl Volume {
    /// Open a volume such as `\\.\C:` for raw reading (requires administrator rights).
    pub fn open(path: &str) -> io::Result<Volume> {
        let wide: Vec<u16> = path.encode_utf16().chain(std::iter::once(0)).collect();
        let h = unsafe {
            CreateFileW(
                wide.as_ptr(),
                GENERIC_READ,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                std::ptr::null_mut(),
                OPEN_EXISTING,
                0,
                std::ptr::null_mut(),
            )
        };
        if h == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        Ok(Volume { h })
    }

    /// Read exactly `buf.len()` bytes at `offset`. Offset and length must be sector aligned.
    pub fn read_at(&self, offset: u64, buf: &mut [u8]) -> io::Result<()> {
        if unsafe { SetFilePointerEx(self.h, offset as i64, std::ptr::null_mut(), FILE_BEGIN) } == 0
        {
            return Err(io::Error::last_os_error());
        }
        let mut done = 0usize;
        while done < buf.len() {
            let want = (buf.len() - done).min(1 << 30) as u32;
            let mut got = 0u32;
            let ok = unsafe {
                ReadFile(
                    self.h,
                    buf[done..].as_mut_ptr(),
                    want,
                    &mut got,
                    std::ptr::null_mut(),
                )
            };
            if ok == 0 {
                return Err(io::Error::last_os_error());
            }
            if got == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "short read"));
            }
            done += got as usize;
        }
        Ok(())
    }
}

impl Drop for Volume {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.h) };
    }
}
