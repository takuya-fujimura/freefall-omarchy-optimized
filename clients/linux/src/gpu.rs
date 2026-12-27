//! GPU readback of DMA-BUF frames the CPU cannot read as rows (tiled,
//! compressed or implicit layouts; public #967, #1977): EGL imports the
//! buffer as an image, GL binds it to a texture on a framebuffer and
//! glReadPixels copies it out as RGBA rows. Linux only.
//!
//! libEGL.so.1 and libGLESv2.so.2 are loaded at run time (dlopen), so the
//! client still starts on a desktop without them; a tiled buffer is then
//! skipped with the reason ([`crate::frames::Skip::GpuRead`]). The display
//! is the first EGL device that names a DRM render node (a real GPU, NVIDIA
//! included), else Mesa's surfaceless platform. Everything here stays
//! on the thread that opened it (PipeWire's).
//!
//! Nothing runs unless the compositor sends such buffers: shared memory and
//! linear DMA-BUFs never open it (`pw.rs`).

use std::ffi::{CStr, c_char, c_int, c_void};

use crate::frames::{DmaBufPlane, GpuReadback, RawFrame};
use crate::pixels::PixelFormat;

type EglDisplay = *mut c_void;
type EglContext = *mut c_void;
type EglImage = *mut c_void;
type EglDevice = *mut c_void;
type EglInt = i32;
type EglBoolean = u32;

const EGL_NONE: EglInt = 0x3038;
const EGL_EXTENSIONS: EglInt = 0x3055;
const EGL_OPENGL_ES_API: u32 = 0x30A0;
const EGL_CONTEXT_CLIENT_VERSION: EglInt = 0x3098;
const EGL_PLATFORM_SURFACELESS_MESA: u32 = 0x31DD;
const EGL_PLATFORM_DEVICE_EXT: u32 = 0x313F;
const EGL_DRM_RENDER_NODE_FILE_EXT: EglInt = 0x3377;
const EGL_LINUX_DMA_BUF_EXT: u32 = 0x3270;
const EGL_WIDTH: EglInt = 0x3057;
const EGL_HEIGHT: EglInt = 0x3056;
const EGL_LINUX_DRM_FOURCC_EXT: EglInt = 0x3271;
const EGL_DMA_BUF_PLANE0_FD_EXT: EglInt = 0x3272;
const EGL_DMA_BUF_PLANE0_OFFSET_EXT: EglInt = 0x3273;
const EGL_DMA_BUF_PLANE0_PITCH_EXT: EglInt = 0x3274;
const EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT: EglInt = 0x3443;
const EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT: EglInt = 0x3444;

const GL_TEXTURE_2D: u32 = 0x0DE1;
const GL_FRAMEBUFFER: u32 = 0x8D40;
const GL_COLOR_ATTACHMENT0: u32 = 0x8CE0;
const GL_FRAMEBUFFER_COMPLETE: u32 = 0x8CD5;
const GL_RGBA: u32 = 0x1908;
const GL_UNSIGNED_BYTE: u32 = 0x1401;
const GL_PACK_ALIGNMENT: u32 = 0x0D05;
const GL_NO_ERROR: u32 = 0;

const RTLD_NOW: c_int = 2;

unsafe extern "C" {
    fn dlopen(filename: *const c_char, flag: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
}

/// One symbol as a function pointer of type `F`, or why not.
///
/// # Safety
/// `F` must be the C signature of `name`.
unsafe fn sym<F: Copy>(lib: *mut c_void, name: &CStr) -> Result<F, String> {
    // SAFETY: lib is a handle from dlopen; name is NUL-terminated.
    let p = unsafe { dlsym(lib, name.as_ptr()) };
    if p.is_null() {
        return Err(format!("{} not found", name.to_string_lossy()));
    }
    // SAFETY: the caller names the right signature; F is a fn pointer.
    Ok(unsafe { std::mem::transmute_copy::<*mut c_void, F>(&p) })
}

fn open_lib(name: &CStr) -> Result<*mut c_void, String> {
    // SAFETY: name is NUL-terminated; the handle is kept for the process.
    let lib = unsafe { dlopen(name.as_ptr(), RTLD_NOW) };
    if lib.is_null() {
        Err(format!("{} could not be loaded", name.to_string_lossy()))
    } else {
        Ok(lib)
    }
}

struct Egl {
    get_proc_address: unsafe extern "C" fn(*const c_char) -> *mut c_void,
    query_string: unsafe extern "C" fn(EglDisplay, EglInt) -> *const c_char,
    initialize: unsafe extern "C" fn(EglDisplay, *mut EglInt, *mut EglInt) -> EglBoolean,
    terminate: unsafe extern "C" fn(EglDisplay) -> EglBoolean,
    bind_api: unsafe extern "C" fn(u32) -> EglBoolean,
    create_context: unsafe extern "C" fn(EglDisplay, *mut c_void, EglContext, *const EglInt) -> EglContext,
    destroy_context: unsafe extern "C" fn(EglDisplay, EglContext) -> EglBoolean,
    make_current: unsafe extern "C" fn(EglDisplay, *mut c_void, *mut c_void, EglContext) -> EglBoolean,
    get_error: unsafe extern "C" fn() -> EglInt,
}

type GetPlatformDisplay = unsafe extern "C" fn(u32, *mut c_void, *const EglInt) -> EglDisplay;
type CreateImage = unsafe extern "C" fn(EglDisplay, EglContext, u32, *mut c_void, *const EglInt) -> EglImage;
type DestroyImage = unsafe extern "C" fn(EglDisplay, EglImage) -> EglBoolean;
type QueryModifiers =
    unsafe extern "C" fn(EglDisplay, EglInt, EglInt, *mut u64, *mut EglBoolean, *mut EglInt) -> EglBoolean;
type ImageTargetTexture = unsafe extern "C" fn(u32, EglImage);

struct EglExt {
    get_platform_display: GetPlatformDisplay,
    create_image: CreateImage,
    destroy_image: DestroyImage,
    query_modifiers: Option<QueryModifiers>,
    image_target_texture: ImageTargetTexture,
}

struct Gl {
    gen_textures: unsafe extern "C" fn(i32, *mut u32),
    delete_textures: unsafe extern "C" fn(i32, *const u32),
    bind_texture: unsafe extern "C" fn(u32, u32),
    gen_framebuffers: unsafe extern "C" fn(i32, *mut u32),
    delete_framebuffers: unsafe extern "C" fn(i32, *const u32),
    bind_framebuffer: unsafe extern "C" fn(u32, u32),
    framebuffer_texture_2d: unsafe extern "C" fn(u32, u32, u32, u32, i32),
    check_framebuffer_status: unsafe extern "C" fn(u32) -> u32,
    pixel_store_i: unsafe extern "C" fn(u32, i32),
    read_pixels: unsafe extern "C" fn(i32, i32, i32, i32, u32, u32, *mut c_void),
    get_error: unsafe extern "C" fn() -> u32,
}

/// An EGL display and GLES context for reading DMA-BUFs back.
pub struct Gpu {
    egl: Egl,
    ext: EglExt,
    gl: Gl,
    display: EglDisplay,
    context: EglContext,
    /// Which display it found, for the diagnostics line.
    pub what: String,
}

fn has_ext(list: *const c_char, name: &str) -> bool {
    if list.is_null() {
        return false;
    }
    // SAFETY: EGL returns a NUL-terminated, static extension string.
    let s = unsafe { CStr::from_ptr(list) }.to_string_lossy();
    s.split_ascii_whitespace().any(|e| e == name)
}

impl Gpu {
    /// Load EGL and GLES and make a surfaceless context, or say why not.
    pub fn open() -> Result<Gpu, String> {
        let egl_lib = open_lib(c"libEGL.so.1")?;
        let gl_lib = open_lib(c"libGLESv2.so.2")?;
        // SAFETY: each signature is the EGL 1.5 / GLES 2.0 C prototype.
        let egl = unsafe {
            Egl {
                get_proc_address: sym(egl_lib, c"eglGetProcAddress")?,
                query_string: sym(egl_lib, c"eglQueryString")?,
                initialize: sym(egl_lib, c"eglInitialize")?,
                terminate: sym(egl_lib, c"eglTerminate")?,
                bind_api: sym(egl_lib, c"eglBindAPI")?,
                create_context: sym(egl_lib, c"eglCreateContext")?,
                destroy_context: sym(egl_lib, c"eglDestroyContext")?,
                make_current: sym(egl_lib, c"eglMakeCurrent")?,
                get_error: sym(egl_lib, c"eglGetError")?,
            }
        };
        // SAFETY: as above; glGetError and friends are GLES 2.0 core.
        let gl = unsafe {
            Gl {
                gen_textures: sym(gl_lib, c"glGenTextures")?,
                delete_textures: sym(gl_lib, c"glDeleteTextures")?,
                bind_texture: sym(gl_lib, c"glBindTexture")?,
                gen_framebuffers: sym(gl_lib, c"glGenFramebuffers")?,
                delete_framebuffers: sym(gl_lib, c"glDeleteFramebuffers")?,
                bind_framebuffer: sym(gl_lib, c"glBindFramebuffer")?,
                framebuffer_texture_2d: sym(gl_lib, c"glFramebufferTexture2D")?,
                check_framebuffer_status: sym(gl_lib, c"glCheckFramebufferStatus")?,
                pixel_store_i: sym(gl_lib, c"glPixelStorei")?,
                read_pixels: sym(gl_lib, c"glReadPixels")?,
                get_error: sym(gl_lib, c"glGetError")?,
            }
        };
        let proc = |name: &CStr| -> *mut c_void {
            // SAFETY: eglGetProcAddress takes a NUL-terminated name.
            unsafe { (egl.get_proc_address)(name.as_ptr()) }
        };
        let need = |name: &CStr| -> Result<*mut c_void, String> {
            let p = proc(name);
            if p.is_null() {
                Err(format!("{} not available", name.to_string_lossy()))
            } else {
                Ok(p)
            }
        };
        // SAFETY: client extensions are queried on EGL_NO_DISPLAY.
        let client = unsafe { (egl.query_string)(std::ptr::null_mut(), EGL_EXTENSIONS) };
        // SAFETY (all transmutes below): each pointer came from
        // eglGetProcAddress for the named function with this prototype.
        let ext = unsafe {
            EglExt {
                get_platform_display: std::mem::transmute::<*mut c_void, GetPlatformDisplay>(need(
                    c"eglGetPlatformDisplayEXT",
                )?),
                create_image: std::mem::transmute::<*mut c_void, CreateImage>(need(c"eglCreateImageKHR")?),
                destroy_image: std::mem::transmute::<*mut c_void, DestroyImage>(need(c"eglDestroyImageKHR")?),
                query_modifiers: {
                    let p = proc(c"eglQueryDmaBufModifiersEXT");
                    (!p.is_null()).then(|| std::mem::transmute::<*mut c_void, QueryModifiers>(p))
                },
                image_target_texture: std::mem::transmute::<*mut c_void, ImageTargetTexture>(need(
                    c"glEGLImageTargetTexture2DOES",
                )?),
            }
        };
        // A GPU device first: with glvnd, Mesa's surfaceless platform is
        // listed on NVIDIA machines too, where it is only the software
        // renderer (linear buffers only). Surfaceless when no device names a
        // render node (Mesa without one, a machine with no GPU).
        let device = if has_ext(client, "EGL_EXT_platform_device") {
            Self::device_display(&ext, &need)
        } else {
            None
        };
        let (display, what) = match device {
            Some(found) => found,
            None if has_ext(client, "EGL_MESA_platform_surfaceless") => {
                // SAFETY: the surfaceless platform takes no native display.
                let d = unsafe {
                    (ext.get_platform_display)(EGL_PLATFORM_SURFACELESS_MESA, std::ptr::null_mut(), std::ptr::null())
                };
                (d, "EGL surfaceless".to_string())
            }
            None => return Err("EGL has no GPU device and no surfaceless platform".into()),
        };
        if display.is_null() {
            return Err(format!("no EGL display ({what})"));
        }
        let (mut major, mut minor) = (0, 0);
        // SAFETY: display came from eglGetPlatformDisplayEXT.
        if unsafe { (egl.initialize)(display, &mut major, &mut minor) } == 0 {
            // SAFETY: plain error query.
            return Err(format!("eglInitialize failed (0x{:x})", unsafe { (egl.get_error)() }));
        }
        let done = |why: String| -> Result<Gpu, String> {
            // SAFETY: display was initialized above.
            unsafe { (egl.terminate)(display) };
            Err(why)
        };
        // SAFETY: display is initialized.
        let exts = unsafe { (egl.query_string)(display, EGL_EXTENSIONS) };
        for e in [
            "EGL_EXT_image_dma_buf_import",
            "EGL_KHR_surfaceless_context",
            "EGL_KHR_no_config_context",
        ] {
            if !has_ext(exts, e) {
                return done(format!("{what} has no {e}"));
            }
        }
        // SAFETY: plain API selection.
        if unsafe { (egl.bind_api)(EGL_OPENGL_ES_API) } == 0 {
            return done("eglBindAPI(GLES) failed".into());
        }
        let attrs = [EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE];
        // SAFETY: no config (EGL_KHR_no_config_context), no share context.
        let context =
            unsafe { (egl.create_context)(display, std::ptr::null_mut(), std::ptr::null_mut(), attrs.as_ptr()) };
        if context.is_null() {
            return done("eglCreateContext failed".into());
        }
        // SAFETY: surfaceless make-current (EGL_KHR_surfaceless_context).
        if unsafe { (egl.make_current)(display, std::ptr::null_mut(), std::ptr::null_mut(), context) } == 0 {
            // SAFETY: context was made on display.
            unsafe { (egl.destroy_context)(display, context) };
            return done("eglMakeCurrent failed".into());
        }
        let what = format!("{what}, EGL {major}.{minor}");
        Ok(Gpu {
            egl,
            ext,
            gl,
            display,
            context,
            what,
        })
    }

    /// The display of the first EGL device that names a DRM render node
    /// (a real GPU; Mesa's software device names none), or None.
    fn device_display(
        ext: &EglExt,
        need: &dyn Fn(&CStr) -> Result<*mut c_void, String>,
    ) -> Option<(EglDisplay, String)> {
        type QueryDevices = unsafe extern "C" fn(EglInt, *mut EglDevice, *mut EglInt) -> EglBoolean;
        type QueryDeviceString = unsafe extern "C" fn(EglDevice, EglInt) -> *const c_char;
        // SAFETY: pointers from eglGetProcAddress for these prototypes.
        let (query_devices, query_string) = unsafe {
            (
                std::mem::transmute::<*mut c_void, QueryDevices>(need(c"eglQueryDevicesEXT").ok()?),
                std::mem::transmute::<*mut c_void, QueryDeviceString>(need(c"eglQueryDeviceStringEXT").ok()?),
            )
        };
        let mut devices = [std::ptr::null_mut(); 16];
        let mut n = 0;
        // SAFETY: devices holds 16 slots.
        if unsafe { query_devices(16, devices.as_mut_ptr(), &mut n) } == 0 || n <= 0 {
            return None;
        }
        let (device, node) = devices[..(n as usize).min(16)].iter().find_map(|&d| {
            // SAFETY: d came from eglQueryDevicesEXT; a device without the
            // render-node extension answers NULL.
            let s = unsafe { query_string(d, EGL_DRM_RENDER_NODE_FILE_EXT) };
            // SAFETY: a non-NULL answer is a NUL-terminated static string.
            (!s.is_null()).then(|| (d, unsafe { CStr::from_ptr(s) }.to_string_lossy().into_owned()))
        })?;
        // SAFETY: the device platform takes an EGLDeviceEXT.
        let d = unsafe { (ext.get_platform_display)(EGL_PLATFORM_DEVICE_EXT, device, std::ptr::null()) };
        (!d.is_null()).then(|| (d, format!("EGL device {node}")))
    }

    /// The modifiers this GPU imports for `fourcc` into a 2D texture
    /// (external-only ones need a shader and are left out).
    pub fn modifiers(&self, fourcc: u32) -> Vec<u64> {
        let Some(query) = self.ext.query_modifiers else {
            return Vec::new();
        };
        let mut n = 0;
        // SAFETY: a size query with no output arrays.
        if unsafe {
            query(
                self.display,
                fourcc as EglInt,
                0,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                &mut n,
            )
        } == 0
            || n <= 0
        {
            return Vec::new();
        }
        let mut mods = vec![0u64; n as usize];
        let mut external = vec![0 as EglBoolean; n as usize];
        // SAFETY: both arrays hold n entries.
        if unsafe {
            query(
                self.display,
                fourcc as EglInt,
                n,
                mods.as_mut_ptr(),
                external.as_mut_ptr(),
                &mut n,
            )
        } == 0
        {
            return Vec::new();
        }
        mods.truncate(n.max(0) as usize);
        mods.into_iter()
            .zip(external)
            .filter(|&(_, ext)| ext == 0)
            .map(|(m, _)| m)
            .collect()
    }
}

/// The EGL attributes that import `plane` (no modifier attributes for an
/// implicit layout, `MOD_INVALID`).
pub fn import_attributes(plane: &DmaBufPlane) -> Vec<EglInt> {
    let mut a = vec![
        EGL_WIDTH,
        plane.width as EglInt,
        EGL_HEIGHT,
        plane.height as EglInt,
        EGL_LINUX_DRM_FOURCC_EXT,
        plane.fourcc as EglInt,
        EGL_DMA_BUF_PLANE0_FD_EXT,
        plane.fd,
        EGL_DMA_BUF_PLANE0_OFFSET_EXT,
        plane.offset as EglInt,
        EGL_DMA_BUF_PLANE0_PITCH_EXT,
        plane.stride as EglInt,
    ];
    if plane.modifier != crate::frames::MOD_INVALID {
        a.extend([
            EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT,
            (plane.modifier & 0xffff_ffff) as u32 as EglInt,
            EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT,
            (plane.modifier >> 32) as u32 as EglInt,
        ]);
    }
    a.push(EGL_NONE);
    a
}

impl GpuReadback for Gpu {
    fn read(&mut self, plane: &DmaBufPlane) -> Result<RawFrame, String> {
        let (w, h) = (plane.width as usize, plane.height as usize);
        if w == 0 || h == 0 {
            return Err("empty buffer".into());
        }
        let attrs = import_attributes(plane);
        // SAFETY: display is initialized; attrs is EGL_NONE-terminated and
        // names the plane's fd, which PipeWire keeps open during process().
        let image = unsafe {
            (self.ext.create_image)(
                self.display,
                std::ptr::null_mut(),
                EGL_LINUX_DMA_BUF_EXT,
                std::ptr::null_mut(),
                attrs.as_ptr(),
            )
        };
        if image.is_null() {
            // SAFETY: plain error query.
            return Err(format!("eglCreateImageKHR failed (0x{:x})", unsafe {
                (self.egl.get_error)()
            }));
        }
        let gl = &self.gl;
        let mut out = vec![0u8; w * h * 4];
        let (mut tex, mut fb) = (0u32, 0u32);
        // SAFETY: our context is current on this thread; every object made
        // here is deleted before returning; `out` holds w*h RGBA pixels and
        // GL_PACK_ALIGNMENT 4 matches its tight rows.
        let status = unsafe {
            (gl.gen_textures)(1, &mut tex);
            (gl.bind_texture)(GL_TEXTURE_2D, tex);
            (self.ext.image_target_texture)(GL_TEXTURE_2D, image);
            (gl.gen_framebuffers)(1, &mut fb);
            (gl.bind_framebuffer)(GL_FRAMEBUFFER, fb);
            (gl.framebuffer_texture_2d)(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
            let status = (gl.check_framebuffer_status)(GL_FRAMEBUFFER);
            if status == GL_FRAMEBUFFER_COMPLETE {
                (gl.pixel_store_i)(GL_PACK_ALIGNMENT, 4);
                (gl.read_pixels)(
                    0,
                    0,
                    w as i32,
                    h as i32,
                    GL_RGBA,
                    GL_UNSIGNED_BYTE,
                    out.as_mut_ptr().cast(),
                );
            }
            let err = (gl.get_error)();
            (gl.bind_framebuffer)(GL_FRAMEBUFFER, 0);
            (gl.delete_framebuffers)(1, &fb);
            (gl.bind_texture)(GL_TEXTURE_2D, 0);
            (gl.delete_textures)(1, &tex);
            (self.ext.destroy_image)(self.display, image);
            (status, err)
        };
        match status {
            (GL_FRAMEBUFFER_COMPLETE, GL_NO_ERROR) => Ok(RawFrame {
                width: plane.width,
                height: plane.height,
                stride: w * 4,
                // glReadPixels(GL_RGBA, GL_UNSIGNED_BYTE): bytes R, G, B, A.
                format: PixelFormat::RGBX,
                data: out,
            }),
            (GL_FRAMEBUFFER_COMPLETE, err) => Err(format!("glReadPixels failed (0x{err:x})")),
            (status, _) => Err(format!(
                "the imported buffer is not a complete framebuffer (0x{status:x})"
            )),
        }
    }
}

impl Drop for Gpu {
    fn drop(&mut self) {
        // SAFETY: context and display were made in open() on this thread.
        unsafe {
            (self.egl.make_current)(
                self.display,
                std::ptr::null_mut(),
                std::ptr::null_mut(),
                std::ptr::null_mut(),
            );
            (self.egl.destroy_context)(self.display, self.context);
            (self.egl.terminate)(self.display);
        }
    }
}

#[cfg(test)]
mod tests {
    use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
    use std::os::unix::fs::FileExt;

    use super::*;
    use crate::frames::{MOD_INVALID, MOD_LINEAR};

    const XR24: u32 = u32::from_le_bytes(*b"XR24");
    const X_TILED: u64 = 0x0100_0000_0000_0001;

    fn plane(modifier: u64) -> DmaBufPlane {
        DmaBufPlane {
            fd: 9,
            offset: 64,
            stride: 7680,
            width: 1920,
            height: 1080,
            fourcc: XR24,
            modifier,
        }
    }

    #[test]
    fn the_import_names_the_plane_and_splits_the_modifier() {
        let a = import_attributes(&plane(X_TILED));
        assert_eq!(
            a,
            [
                EGL_WIDTH,
                1920,
                EGL_HEIGHT,
                1080,
                EGL_LINUX_DRM_FOURCC_EXT,
                XR24 as i32,
                EGL_DMA_BUF_PLANE0_FD_EXT,
                9,
                EGL_DMA_BUF_PLANE0_OFFSET_EXT,
                64,
                EGL_DMA_BUF_PLANE0_PITCH_EXT,
                7680,
                EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT,
                1,
                EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT,
                0x0100_0000,
                EGL_NONE,
            ]
        );
        // An implicit layout names no modifier at all.
        let a = import_attributes(&plane(MOD_INVALID));
        assert!(!a.contains(&EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT));
        assert_eq!(a.last(), Some(&EGL_NONE));
    }

    unsafe extern "C" {
        fn memfd_create(name: *const c_char, flags: u32) -> c_int;
        fn fcntl(fd: c_int, cmd: c_int, ...) -> c_int;
        fn ioctl(fd: c_int, request: std::ffi::c_ulong, ...) -> c_int;
    }

    /// A real DMA-BUF (from /dev/udmabuf) holding `bytes`.
    fn udmabuf(bytes: &[u8]) -> Result<OwnedFd, String> {
        const MFD_ALLOW_SEALING: u32 = 2;
        const F_ADD_SEALS: c_int = 1033;
        const F_SEAL_SHRINK: c_int = 2;
        const UDMABUF_CREATE: std::ffi::c_ulong = 0x4018_7542;
        #[repr(C)]
        struct Create {
            memfd: u32,
            flags: u32,
            offset: u64,
            size: u64,
        }
        // SAFETY: a NUL-terminated name; the fd is owned below.
        let raw = unsafe { memfd_create(c"freefall-gpu-test".as_ptr(), MFD_ALLOW_SEALING) };
        if raw < 0 {
            return Err("memfd_create failed".into());
        }
        // SAFETY: raw is a new descriptor nothing else owns.
        let file = std::fs::File::from(unsafe { OwnedFd::from_raw_fd(raw) });
        file.set_len(bytes.len() as u64).map_err(|e| e.to_string())?;
        file.write_all_at(bytes, 0).map_err(|e| e.to_string())?;
        // SAFETY: plain fcntl on our memfd.
        if unsafe { fcntl(raw, F_ADD_SEALS, F_SEAL_SHRINK) } < 0 {
            return Err("sealing the memfd failed".into());
        }
        let dev = std::fs::File::options()
            .read(true)
            .write(true)
            .open("/dev/udmabuf")
            .map_err(|e| format!("/dev/udmabuf: {e}"))?;
        let mut create = Create {
            memfd: raw as u32,
            flags: 1, // UDMABUF_FLAGS_CLOEXEC
            offset: 0,
            size: bytes.len() as u64,
        };
        // SAFETY: the ioctl reads one udmabuf_create and returns a new fd.
        let buf = unsafe { ioctl(dev.as_raw_fd(), UDMABUF_CREATE, &mut create) };
        if buf < 0 {
            return Err("UDMABUF_CREATE failed".into());
        }
        // SAFETY: buf is a new descriptor nothing else owns.
        Ok(unsafe { OwnedFd::from_raw_fd(buf) })
    }

    /// End to end on a machine with /dev/udmabuf and EGL (Mesa's llvmpipe
    /// will do): a known BGRx picture in a linear DMA-BUF comes back from the
    /// GPU path as the same picture, top row first, bytes R, G, B. Opt-in
    /// (FREEFALL_GPU_TEST=1): it needs a writable /dev/udmabuf.
    #[test]
    fn a_real_dma_buf_reads_back_through_egl_in_row_order() {
        if std::env::var("FREEFALL_GPU_TEST").as_deref() != Ok("1") {
            eprintln!("skipped: set FREEFALL_GPU_TEST=1 on a machine with /dev/udmabuf and EGL");
            return;
        }
        let (w, h) = (64usize, 32usize);
        let mut bytes = vec![0u8; w * h * 4];
        for y in 0..h {
            for x in 0..w {
                // BGRx: B, G, R, X.
                bytes[(y * w + x) * 4..][..4].copy_from_slice(&[x as u8 * 3, y as u8 * 7, 200, 0]);
            }
        }
        let fd = udmabuf(&bytes).expect("a udmabuf");
        let mut gpu = Gpu::open().expect("EGL");
        eprintln!("{}: XR24 modifiers {:x?}", gpu.what, gpu.modifiers(XR24));
        let frame = gpu
            .read(&DmaBufPlane {
                fd: fd.as_raw_fd(),
                offset: 0,
                stride: (w * 4) as u32,
                width: w as u32,
                height: h as u32,
                fourcc: XR24,
                modifier: MOD_LINEAR,
            })
            .expect("read back");
        assert_eq!([frame.width, frame.height, frame.stride as u32], [64, 32, 256]);
        assert_eq!(frame.format, PixelFormat::RGBX);
        for y in 0..h {
            for x in 0..w {
                let got = &frame.data[(y * w + x) * 4..][..3];
                assert_eq!(got, [200, y as u8 * 7, x as u8 * 3], "pixel {x},{y}");
            }
        }
    }
}
