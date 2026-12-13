//! Hardware-accelerated Direct2D + DirectWrite Frame-1 Selling Queue splash screen.
//!
//! Renders FSNE's signature Selling Queue animation (`ui/boot_animation.html`) natively with
//! per-primitive vector antialiasing, sub-pixel float positioning, clipped rounded bars, soft
//! shadows, gradient fades, and DirectWrite ClearType typography from Frame 1 (<5 ms) before
//! WebView2 initializes. Keeps cached device/font resources across frames (zero per-frame
//! bitmap/font/brush allocation churn) and drops its GPU render target immediately once
//! WebView2 is revealed.

#![cfg(windows)]

use crate::animation::{
    compute_layout_scale, evaluate_queue_frame, AXIS_TICKS, AXIS_Y, BATCHES, LANE_X, PLOT_H,
    PLOT_W, RES_X, SEP_X,
};
use crate::win_util::{append_log, wide};
use std::mem::ManuallyDrop;
use std::path::Path;
use std::time::Instant;
use windows::core::{Interface, PCWSTR};
use windows::Win32::Foundation::{COLORREF, D2DERR_RECREATE_TARGET, HWND, RECT};
use windows::Win32::Graphics::Direct2D::Common::{
    D2D1_ALPHA_MODE_IGNORE, D2D1_COLOR_F, D2D1_FIGURE_BEGIN_FILLED, D2D1_FIGURE_END_CLOSED,
    D2D1_GRADIENT_STOP, D2D1_PIXEL_FORMAT, D2D_RECT_F,
};
use windows::Win32::Graphics::Direct2D::{
    D2D1CreateFactory, ID2D1DCRenderTarget, ID2D1Factory, ID2D1Geometry, ID2D1Layer,
    ID2D1LinearGradientBrush, ID2D1PathGeometry, ID2D1SolidColorBrush,
    D2D1_ANTIALIAS_MODE_PER_PRIMITIVE, D2D1_DRAW_TEXT_OPTIONS_NONE, D2D1_ELLIPSE,
    D2D1_EXTEND_MODE_CLAMP, D2D1_FACTORY_TYPE_SINGLE_THREADED, D2D1_FEATURE_LEVEL_DEFAULT,
    D2D1_GAMMA_2_2, D2D1_LAYER_OPTIONS_NONE, D2D1_LAYER_PARAMETERS,
    D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES, D2D1_RENDER_TARGET_PROPERTIES,
    D2D1_RENDER_TARGET_TYPE_DEFAULT, D2D1_RENDER_TARGET_USAGE_NONE, D2D1_ROUNDED_RECT,
    D2D1_TEXT_ANTIALIAS_MODE_CLEARTYPE,
};
use windows::Win32::Graphics::DirectWrite::{
    DWriteCreateFactory, IDWriteFactory, IDWriteFontCollection, IDWriteTextFormat,
    IDWriteTextLayout, IDWriteTextLayout1, DWRITE_FACTORY_TYPE_SHARED, DWRITE_FONT_STRETCH_NORMAL,
    DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT, DWRITE_MEASURING_MODE_NATURAL,
    DWRITE_PARAGRAPH_ALIGNMENT, DWRITE_PARAGRAPH_ALIGNMENT_CENTER, DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
    DWRITE_TEXT_ALIGNMENT, DWRITE_TEXT_ALIGNMENT_CENTER, DWRITE_TEXT_ALIGNMENT_LEADING,
    DWRITE_TEXT_ALIGNMENT_TRAILING, DWRITE_TEXT_METRICS, DWRITE_TEXT_RANGE,
    DWRITE_WORD_WRAPPING_NO_WRAP, DWRITE_WORD_WRAPPING_WRAP,
};
use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM;
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateSolidBrush, DeleteDC, DeleteObject,
    DrawTextW, FillRect, FrameRect, GetDC, ReleaseDC, SelectObject, SetBkMode, SetTextColor,
    DT_CENTER, DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, DT_WORDBREAK, HBITMAP, HDC, HGDIOBJ,
    SRCCOPY, TRANSPARENT,
};
use windows::Win32::UI::HiDpi::GetDpiForWindow;
use windows::Win32::UI::WindowsAndMessaging::GetClientRect;
use windows_numerics::{Matrix3x2, Vector2};

const IDENTITY_MATRIX: Matrix3x2 = Matrix3x2 {
    M11: 1.0,
    M12: 0.0,
    M21: 0.0,
    M22: 1.0,
    M31: 0.0,
    M32: 0.0,
};

const fn rgba(r: u8, g: u8, b: u8, a: f32) -> D2D1_COLOR_F {
    D2D1_COLOR_F {
        r: r as f32 / 255.0,
        g: g as f32 / 255.0,
        b: b as f32 / 255.0,
        a,
    }
}

const fn rgb_f(r: u8, g: u8, b: u8) -> D2D1_COLOR_F {
    rgba(r, g, b, 1.0)
}

fn with_alpha(c: D2D1_COLOR_F, a: f32) -> D2D1_COLOR_F {
    D2D1_COLOR_F {
        a: (c.a * a).clamp(0.0, 1.0),
        ..c
    }
}

fn rect_f(left: f32, top: f32, right: f32, bottom: f32) -> D2D_RECT_F {
    D2D_RECT_F {
        left,
        top,
        right,
        bottom,
    }
}

fn vec2(x: f32, y: f32) -> Vector2 {
    Vector2 { X: x, Y: y }
}

const COL_BG: D2D1_COLOR_F = rgb_f(0xF5, 0xF6, 0xF8); // #f5f6f8
const COL_CARD: D2D1_COLOR_F = rgb_f(0xFF, 0xFF, 0xFF); // #ffffff
const COL_BORDER: D2D1_COLOR_F = rgb_f(0xE3, 0xE6, 0xED); // #e3e6ed
const COL_SEP: D2D1_COLOR_F = rgb_f(0xEE, 0xF0, 0xF4); // #eef0f4
const COL_TRACK: D2D1_COLOR_F = rgb_f(0xE8, 0xEB, 0xF2); // #e8ebf2
const COL_GHOST: D2D1_COLOR_F = rgb_f(0xE3, 0xE7, 0xEF); // #e3e7ef
const COL_GHOST_PINK: D2D1_COLOR_F = rgb_f(0xF8, 0xD2, 0xD7); // #f8d2d7
const COL_MARK_BG: D2D1_COLOR_F = rgb_f(0x12, 0x15, 0x28); // #121528
const COL_GOLD: D2D1_COLOR_F = rgb_f(0xF0, 0xAE, 0x3C); // #F0AE3C
const COL_GREEN: D2D1_COLOR_F = rgb_f(0x4C, 0xC2, 0x7A); // #4cc27a
const COL_INK: D2D1_COLOR_F = rgb_f(0x14, 0x16, 0x1B); // #14161b
const COL_INK2: D2D1_COLOR_F = rgb_f(0x4B, 0x51, 0x60); // #4b5160
const COL_MUTED: D2D1_COLOR_F = rgb_f(0x84, 0x8B, 0x9A); // #848b9a
const COL_AXIS: D2D1_COLOR_F = rgb_f(0x9A, 0xA1, 0xB1); // #9aa1b1
const COL_AXIS_TICK: D2D1_COLOR_F = rgb_f(0xCD, 0xD2, 0xDF); // #cdd2df
const COL_EXP: D2D1_COLOR_F = rgb_f(0xEE, 0x8B, 0x96); // #ee8b96
const COL_EXP_TEXT: D2D1_COLOR_F = rgb_f(0xD0, 0x47, 0x5A); // #d0475a
const COL_LND: D2D1_COLOR_F = rgb_f(0xB0, 0x1F, 0x2C); // #b01f2c
const COL_ACCENT: D2D1_COLOR_F = rgb_f(0x22, 0x43, 0xD8); // #2243d8
const COL_ERR_TEXT: D2D1_COLOR_F = rgb_f(0xC6, 0x2D, 0x3A); // #c62d3a
const COL_ERR_BG: D2D1_COLOR_F = rgb_f(0xFD, 0xF1, 0xF2); // #fdf1f2
const COL_ERR_BORDER: D2D1_COLOR_F = rgb_f(0xE8, 0xBF, 0xC6); // #e8bfc6
const COL_BTN_HOVER: D2D1_COLOR_F = rgb_f(0x27, 0x2C, 0x3B); // #272c3b

#[derive(Debug, Default, Clone, Copy)]
pub struct SplashButtons {
    pub retry: RECT,
    pub open_log: RECT,
}

#[derive(Debug)]
pub struct SplashState {
    pub status_text: String,
    pub error_text: Option<String>,
    pub buttons: SplashButtons,
    pub hover_retry: bool,
    pub hover_log: bool,
    pub started: Instant,
    pub paused_elapsed: Option<f32>,
}

impl SplashState {
    pub fn new() -> Self {
        Self {
            status_text: "Starting".to_string(),
            error_text: None,
            buttons: SplashButtons::default(),
            hover_retry: false,
            hover_log: false,
            started: Instant::now(),
            paused_elapsed: None,
        }
    }

    pub fn set_error(&mut self, msg: String) {
        if self.paused_elapsed.is_none() {
            self.paused_elapsed = Some(self.started.elapsed().as_secs_f32());
        }
        self.error_text = Some(msg);
    }

    pub fn reset_for_retry(&mut self, status: &str) {
        self.error_text = None;
        self.paused_elapsed = None;
        self.status_text = status.to_string();
        self.started = Instant::now();
    }
}

pub fn pt_in_rect(r: RECT, x: i32, y: i32) -> bool {
    r.right > r.left && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom
}

struct ScaledTypography {
    scale_key: i32,
    brand_layout: IDWriteTextLayout,
    brand_width: f32,
    brand_height: f32,
    brand_top: f32,
    head_title: IDWriteTextFormat,
    head_title_w: f32,
    head_sub: IDWriteTextFormat,
    legend: IDWriteTextFormat,
    legend_widths: [f32; 4],
    mono_lab: IDWriteTextFormat,
    mono_sm_left: IDWriteTextFormat,
    mono_sm_center: IDWriteTextFormat,
    mono_sm_right: IDWriteTextFormat,
    mono_axis_left: IDWriteTextFormat,
    mono_axis_center: IDWriteTextFormat,
    mono_res_reg: IDWriteTextFormat,
    mono_res_bold: IDWriteTextFormat,
    status: IDWriteTextFormat,
    dot_width: f32,
    error: IDWriteTextFormat,
    button: IDWriteTextFormat,
    cached_status_str: String,
    cached_status_w: f32,
}

struct BackBuffer {
    mem_dc: HDC,
    bmp: HBITMAP,
    old_bmp: HGDIOBJ,
    size: (u32, u32),
}

impl BackBuffer {
    unsafe fn create(ref_dc: HDC, w: u32, h: u32) -> Option<Self> {
        let mem_dc = CreateCompatibleDC(Some(ref_dc));
        if mem_dc.is_invalid() {
            return None;
        }
        let bmp = CreateCompatibleBitmap(ref_dc, w as i32, h as i32);
        if bmp.is_invalid() {
            let _ = DeleteDC(mem_dc);
            return None;
        }
        let old_bmp = SelectObject(mem_dc, HGDIOBJ(bmp.0));
        Some(Self {
            mem_dc,
            bmp,
            old_bmp,
            size: (w, h),
        })
    }
}

impl Drop for BackBuffer {
    fn drop(&mut self) {
        unsafe {
            let _ = SelectObject(self.mem_dc, self.old_bmp);
            let _ = DeleteObject(HGDIOBJ(self.bmp.0));
            let _ = DeleteDC(self.mem_dc);
        }
    }
}

struct DeviceResources {
    rt: ID2D1DCRenderTarget,
    brush: ID2D1SolidColorBrush,
    layer: ID2D1Layer,
    batch4_track_brush: ID2D1LinearGradientBrush,
    playhead_line_brush: ID2D1LinearGradientBrush,
    backbuffer: BackBuffer,
}

pub struct SplashRenderer {
    d2d: Option<ID2D1Factory>,
    dwrite: Option<IDWriteFactory>,
    mono_family: String,
    logo_gold_unit: Option<ID2D1PathGeometry>,
    typography: Option<ScaledTypography>,
    device: Option<DeviceResources>,
    d2d_failed: bool,
    logged_error: bool,
}

impl SplashRenderer {
    pub fn new() -> Self {
        unsafe {
            let d2d: Option<ID2D1Factory> =
                D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None).ok();
            let dwrite: Option<IDWriteFactory> =
                DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED).ok();
            let mono_family = dwrite
                .as_ref()
                .map(|dw| resolve_mono_family(dw))
                .unwrap_or_else(|| "Consolas".to_string());
            let logo_gold_unit = d2d.as_ref().and_then(|f| build_logo_gold_geometry(f).ok());
            let failed = d2d.is_none() || dwrite.is_none();
            Self {
                d2d,
                dwrite,
                mono_family,
                logo_gold_unit,
                typography: None,
                device: None,
                d2d_failed: failed,
                logged_error: false,
            }
        }
    }

    pub fn is_gpu_ready(&self) -> bool {
        !self.d2d_failed
    }

    /// Release GPU swapchain / render-target memory once WebView2 is revealed.
    pub fn release_target(&mut self) {
        self.device = None;
    }

    fn log_once(&mut self, shell_log: &Path, msg: &str) {
        if !self.logged_error {
            self.logged_error = true;
            append_log(shell_log, msg);
        }
    }

    /// Paint one splash frame via Direct2D (or GDI fallback if Direct2D is unavailable).
    /// Returns `true` if painted via Direct2D.
    pub fn paint(
        &mut self,
        hwnd: HWND,
        fallback_hdc: Option<HDC>,
        state: &mut SplashState,
        shell_log: &Path,
    ) -> bool {
        let mut rc = RECT::default();
        unsafe {
            let _ = GetClientRect(hwnd, &mut rc);
        }
        let w = (rc.right - rc.left).max(1) as u32;
        let h = (rc.bottom - rc.top).max(1) as u32;

        if !self.d2d_failed {
            match self.ensure_device(hwnd, w, h) {
                Ok(()) => {
                    let dpi = {
                        let d = unsafe { GetDpiForWindow(hwnd) };
                        if d == 0 { 96 } else { d }
                    };
                    let k = compute_layout_scale(
                        w as f32,
                        h as f32,
                        dpi as f32 / 96.0,
                        state.error_text.is_some(),
                    );
                    match self.ensure_typography(k, &state.status_text) {
                        Ok(()) => match self.paint_d2d(hwnd, fallback_hdc, w, h, k, state) {
                            Ok(()) => return true,
                            Err(err) if err.code() == D2DERR_RECREATE_TARGET => {
                                self.device = None;
                                if self.ensure_device(hwnd, w, h).is_ok()
                                    && self.paint_d2d(hwnd, fallback_hdc, w, h, k, state).is_ok()
                                {
                                    return true;
                                }
                            }
                            Err(err) => {
                                self.log_once(
                                    shell_log,
                                    &format!("Splash Direct2D paint failed: {err:?}"),
                                );
                                self.device = None;
                            }
                        },
                        Err(err) => {
                            self.log_once(
                                shell_log,
                                &format!("Splash DirectWrite typography failed: {err:?}"),
                            );
                            self.d2d_failed = true;
                        }
                    }
                }
                Err(err) => {
                    self.log_once(
                        shell_log,
                        &format!("Splash Direct2D device init failed: {err:?}"),
                    );
                    self.d2d_failed = true;
                }
            }
        }

        if let Some(hdc) = fallback_hdc {
            paint_gdi_fallback(hdc, w as i32, h as i32, state);
        }
        false
    }

    fn ensure_device(&mut self, hwnd: HWND, w: u32, h: u32) -> windows::core::Result<()> {
        if let Some(ref mut dev) = self.device {
            if dev.backbuffer.size != (w, h) {
                unsafe {
                    let screen_dc = GetDC(Some(hwnd));
                    let rebuilt = BackBuffer::create(screen_dc, w, h);
                    let _ = ReleaseDC(Some(hwnd), screen_dc);
                    let Some(bb) = rebuilt else {
                        return Err(windows::core::Error::from_thread());
                    };
                    dev.backbuffer = bb;
                }
            }
            return Ok(());
        }

        let Some(ref d2d) = self.d2d else {
            self.d2d_failed = true;
            return Err(windows::core::Error::from_thread());
        };

        unsafe {
            let screen_dc = GetDC(Some(hwnd));
            let backbuffer = BackBuffer::create(screen_dc, w, h);
            let _ = ReleaseDC(Some(hwnd), screen_dc);
            let Some(backbuffer) = backbuffer else {
                return Err(windows::core::Error::from_thread());
            };

            let rt_props = D2D1_RENDER_TARGET_PROPERTIES {
                r#type: D2D1_RENDER_TARGET_TYPE_DEFAULT,
                pixelFormat: D2D1_PIXEL_FORMAT {
                    format: DXGI_FORMAT_B8G8R8A8_UNORM,
                    alphaMode: D2D1_ALPHA_MODE_IGNORE,
                },
                dpiX: 96.0,
                dpiY: 96.0,
                usage: D2D1_RENDER_TARGET_USAGE_NONE,
                minLevel: D2D1_FEATURE_LEVEL_DEFAULT,
            };
            let rt = d2d.CreateDCRenderTarget(&rt_props)?;
            rt.SetDpi(96.0, 96.0);
            rt.SetAntialiasMode(D2D1_ANTIALIAS_MODE_PER_PRIMITIVE);
            rt.SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_CLEARTYPE);

            let brush = rt.CreateSolidColorBrush(&COL_INK, None)?;
            let layer = rt.CreateLayer(None)?;

            let track_stops = [
                D2D1_GRADIENT_STOP {
                    position: 0.0,
                    color: COL_TRACK,
                },
                D2D1_GRADIENT_STOP {
                    position: 0.75,
                    color: COL_TRACK,
                },
                D2D1_GRADIENT_STOP {
                    position: 1.0,
                    color: with_alpha(COL_TRACK, 0.0),
                },
            ];
            let track_stop_coll = rt.CreateGradientStopCollection(
                &track_stops,
                D2D1_GAMMA_2_2,
                D2D1_EXTEND_MODE_CLAMP,
            )?;
            let batch4_track_brush = rt.CreateLinearGradientBrush(
                &D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES {
                    startPoint: vec2(0.0, 0.0),
                    endPoint: vec2(1.0, 0.0),
                },
                None,
                &track_stop_coll,
            )?;

            let ph_stops = [
                D2D1_GRADIENT_STOP {
                    position: 0.0,
                    color: with_alpha(COL_ACCENT, 0.0),
                },
                D2D1_GRADIENT_STOP {
                    position: 0.12,
                    color: with_alpha(COL_ACCENT, 0.34),
                },
                D2D1_GRADIENT_STOP {
                    position: 0.88,
                    color: with_alpha(COL_ACCENT, 0.34),
                },
                D2D1_GRADIENT_STOP {
                    position: 1.0,
                    color: with_alpha(COL_ACCENT, 0.0),
                },
            ];
            let ph_stop_coll = rt.CreateGradientStopCollection(
                &ph_stops,
                D2D1_GAMMA_2_2,
                D2D1_EXTEND_MODE_CLAMP,
            )?;
            let playhead_line_brush = rt.CreateLinearGradientBrush(
                &D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES {
                    startPoint: vec2(0.0, 0.0),
                    endPoint: vec2(0.0, 1.0),
                },
                None,
                &ph_stop_coll,
            )?;

            self.device = Some(DeviceResources {
                rt,
                brush,
                layer,
                batch4_track_brush,
                playhead_line_brush,
                backbuffer,
            });
        }
        Ok(())
    }

    fn ensure_typography(&mut self, k: f32, status_text: &str) -> windows::core::Result<()> {
        let Some(ref dw) = self.dwrite else {
            return Err(windows::core::Error::from_thread());
        };
        let scale_key = (k * 200.0).round() as i32;
        let rebuild = self
            .typography
            .as_ref()
            .map(|t| t.scale_key != scale_key)
            .unwrap_or(true);

        if rebuild {
            let ui = "Segoe UI";
            let mono = &self.mono_family;
            unsafe {
                let brand_px = (36.0 * k).max(12.0);
                let brand_fmt = make_text_format(
                    dw,
                    ui,
                    650,
                    brand_px,
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
                    false,
                )?;
                let brand_u16 = wide_no_nul("FSNE");
                let brand_layout = dw.CreateTextLayout(&brand_u16, &brand_fmt, 1000.0, brand_px * 2.0)?;
                if let Ok(layout1) = brand_layout.cast::<IDWriteTextLayout1>() {
                    let spacing = 0.18 * brand_px;
                    // Apply tracking between letters so the wordmark centers optically without trailing whitespace.
                    let _ = layout1.SetCharacterSpacing(
                        0.0,
                        spacing,
                        0.0,
                        DWRITE_TEXT_RANGE {
                            startPosition: 0,
                            length: 3,
                        },
                    );
                }
                let mut bm = DWRITE_TEXT_METRICS::default();
                brand_layout.GetMetrics(&mut bm)?;

                let head_title = make_text_format(
                    dw,
                    ui,
                    600,
                    (12.5 * k).max(8.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let head_sub = make_text_format(
                    dw,
                    ui,
                    450,
                    (12.5 * k).max(8.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let legend = make_text_format(
                    dw,
                    ui,
                    450,
                    (11.5 * k).max(8.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_lab = make_text_format(
                    dw,
                    mono,
                    500,
                    (10.5 * k).max(7.5),
                    DWRITE_TEXT_ALIGNMENT_TRAILING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_sm_left = make_text_format(
                    dw,
                    mono,
                    500,
                    (9.5 * k).max(7.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_sm_center = make_text_format(
                    dw,
                    mono,
                    500,
                    (9.5 * k).max(7.0),
                    DWRITE_TEXT_ALIGNMENT_CENTER,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_sm_right = make_text_format(
                    dw,
                    mono,
                    500,
                    (9.5 * k).max(7.0),
                    DWRITE_TEXT_ALIGNMENT_TRAILING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_axis_left = make_text_format(
                    dw,
                    mono,
                    500,
                    (10.0 * k).max(7.5),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
                    false,
                )?;
                let mono_axis_center = make_text_format(
                    dw,
                    mono,
                    500,
                    (10.0 * k).max(7.5),
                    DWRITE_TEXT_ALIGNMENT_CENTER,
                    DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
                    false,
                )?;
                let mono_res_reg = make_text_format(
                    dw,
                    mono,
                    500,
                    (11.0 * k).max(8.0),
                    DWRITE_TEXT_ALIGNMENT_TRAILING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let mono_res_bold = make_text_format(
                    dw,
                    mono,
                    600,
                    (11.0 * k).max(8.0),
                    DWRITE_TEXT_ALIGNMENT_TRAILING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let status = make_text_format(
                    dw,
                    ui,
                    450,
                    (15.0 * k).max(10.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;
                let error = make_text_format(
                    dw,
                    ui,
                    500,
                    (14.0 * k).max(10.0),
                    DWRITE_TEXT_ALIGNMENT_LEADING,
                    DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
                    true,
                )?;
                let button = make_text_format(
                    dw,
                    ui,
                    600,
                    (13.0 * k).max(9.5),
                    DWRITE_TEXT_ALIGNMENT_CENTER,
                    DWRITE_PARAGRAPH_ALIGNMENT_CENTER,
                    false,
                )?;

                let head_title_w = measure_width(dw, &head_title, "Selling queue");
                let legend_widths = [
                    measure_width(dw, &legend, "Run rate"),
                    measure_width(dw, &legend, "Stock"),
                    measure_width(dw, &legend, "Exposure"),
                    measure_width(dw, &legend, "LND FC"),
                ];
                let dot_width = measure_width(dw, &status, ".");
                let clean = status_text.trim_end_matches('.');
                let cached_status_w = measure_width(dw, &status, clean);

                self.typography = Some(ScaledTypography {
                    scale_key,
                    brand_layout,
                    brand_width: bm.width,
                    brand_height: bm.height,
                    brand_top: bm.top,
                    head_title,
                    head_title_w,
                    head_sub,
                    legend,
                    legend_widths,
                    mono_lab,
                    mono_sm_left,
                    mono_sm_center,
                    mono_sm_right,
                    mono_axis_left,
                    mono_axis_center,
                    mono_res_reg,
                    mono_res_bold,
                    status,
                    dot_width,
                    error,
                    button,
                    cached_status_str: clean.to_string(),
                    cached_status_w,
                });
            }
        } else if let Some(ref mut typo) = self.typography {
            let clean = status_text.trim_end_matches('.');
            if typo.cached_status_str != clean {
                typo.cached_status_str = clean.to_string();
                typo.cached_status_w = unsafe { measure_width(dw, &typo.status, clean) };
            }
        }
        Ok(())
    }

    fn paint_d2d(
        &mut self,
        hwnd: HWND,
        paint_hdc: Option<HDC>,
        w_u32: u32,
        h_u32: u32,
        k: f32,
        state: &mut SplashState,
    ) -> windows::core::Result<()> {
        let Some(ref d2d) = self.d2d else {
            return Ok(());
        };
        let Some(ref dev) = self.device else {
            return Ok(());
        };
        let Some(ref typo) = self.typography else {
            return Ok(());
        };

        let w = w_u32 as f32;
        let h = h_u32 as f32;
        let rt = &dev.rt;
        let bind_rc = RECT {
            left: 0,
            top: 0,
            right: w_u32 as i32,
            bottom: h_u32 as i32,
        };
        unsafe {
            rt.BindDC(dev.backbuffer.mem_dc, &bind_rc)?;
        }

        let elapsed = state
            .paused_elapsed
            .unwrap_or_else(|| state.started.elapsed().as_secs_f32());
        let frame = evaluate_queue_frame(elapsed);
        let is_error = state.error_text.is_some();

        let card_w = (PLOT_W + 48.0) * k;
        let card_h = (PLOT_H + 54.0) * k;
        let mark_sz = 68.0 * k;
        let brand_gap = 32.0 * k;
        let bottom_h = if is_error { 174.0 * k } else { 52.0 * k };
        let total_h = mark_sz + brand_gap + card_h + bottom_h;

        let cx = w * 0.5;
        let top_y = ((h - total_h) * 0.5).max(20.0 * k);

        unsafe {
            rt.BeginDraw();
            rt.SetTransform(&IDENTITY_MATRIX);
            rt.Clear(Some(&COL_BG));

            let brush = &dev.brush;
            let fill_rect = |l: f32, t: f32, r: f32, b: f32, col: D2D1_COLOR_F| {
                if r <= l || b <= t || col.a <= 0.002 {
                    return;
                }
                brush.SetColor(&col);
                rt.FillRectangle(&rect_f(l, t, r, b), brush);
            };
            let fill_rrect = |l: f32, t: f32, r: f32, b: f32, rad: f32, col: D2D1_COLOR_F| {
                if r <= l || b <= t || col.a <= 0.002 {
                    return;
                }
                brush.SetColor(&col);
                rt.FillRoundedRectangle(
                    &D2D1_ROUNDED_RECT {
                        rect: rect_f(l, t, r, b),
                        radiusX: rad,
                        radiusY: rad,
                    },
                    brush,
                );
            };
            let draw_text_str = |text: &str,
                                 fmt: &IDWriteTextFormat,
                                 l: f32,
                                 t: f32,
                                 r: f32,
                                 b: f32,
                                 col: D2D1_COLOR_F| {
                if col.a <= 0.002 || text.is_empty() {
                    return;
                }
                let u16s = wide_no_nul(text);
                brush.SetColor(&col);
                rt.DrawText(
                    &u16s,
                    fmt,
                    &rect_f(l, t, r, b),
                    brush,
                    D2D1_DRAW_TEXT_OPTIONS_NONE,
                    DWRITE_MEASURING_MODE_NATURAL,
                );
            };

            // 1. Brand header: antialiased FSNE SVG mark + tracked "FSNE" wordmark
            let word_gap = 20.0 * k;
            let brand_total_w = mark_sz + word_gap + typo.brand_width;
            let mark_x = cx - brand_total_w * 0.5;
            let mark_y = top_y;
            let mark_rad = (8.0 / 32.0) * mark_sz;

            // Soft layered drop shadow matching `drop-shadow(0 4px 10px rgba(18,21,40,.18))`
            for (spread, dy, alpha) in [
                (5.0, 5.0, 0.025_f32),
                (3.5, 4.5, 0.035),
                (2.0, 4.0, 0.045),
                (0.8, 3.2, 0.055),
                (0.0, 2.0, 0.04),
            ] {
                let sp = spread * k;
                let off_y = dy * k;
                fill_rrect(
                    mark_x - sp,
                    mark_y + off_y - sp,
                    mark_x + mark_sz + sp,
                    mark_y + mark_sz + off_y + sp,
                    mark_rad + sp * 0.65,
                    rgba(0x12, 0x15, 0x28, alpha),
                );
            }

            // Navy badge background
            fill_rrect(
                mark_x,
                mark_y,
                mark_x + mark_sz,
                mark_y + mark_sz,
                mark_rad,
                COL_MARK_BG,
            );
            let m = |u: f32| (u / 32.0) * mark_sz;
            let mx = |u: f32| mark_x + m(u);
            let my = |v: f32| mark_y + m(v);

            // White top bar (x=7, y=7, w=18, h=4, rx=1.5)
            fill_rrect(mx(7.0), my(7.0), mx(25.0), my(11.0), m(1.5), COL_CARD);
            // Gold angled bar (`M7 14.5h13.5l-2.2 4H7z`) rendered via exact PathGeometry
            if let Some(ref gold_geom) = self.logo_gold_unit {
                let s = mark_sz / 32.0;
                rt.SetTransform(&Matrix3x2 {
                    M11: s,
                    M12: 0.0,
                    M21: 0.0,
                    M22: s,
                    M31: mark_x,
                    M32: mark_y,
                });
                brush.SetColor(&COL_GOLD);
                rt.FillGeometry(gold_geom, brush, None);
                rt.SetTransform(&IDENTITY_MATRIX);
            }
            // White vertical stem (x=7, y=11, w=4.2, h=14, rx=1.5)
            fill_rrect(mx(7.0), my(11.0), mx(11.2), my(25.0), m(1.5), COL_CARD);
            // Green dot (`cx=22.5, cy=22.5, r=2.5`)
            brush.SetColor(&COL_GREEN);
            rt.FillEllipse(
                &D2D1_ELLIPSE {
                    point: vec2(mx(22.5), my(22.5)),
                    radiusX: m(2.5),
                    radiusY: m(2.5),
                },
                brush,
            );

            // Tracked "FSNE" wordmark
            brush.SetColor(&COL_INK);
            rt.DrawTextLayout(
                vec2(
                    mark_x + mark_sz + word_gap,
                    mark_y + (mark_sz - typo.brand_height) * 0.5 - typo.brand_top,
                ),
                &typo.brand_layout,
                brush,
                D2D1_DRAW_TEXT_OPTIONS_NONE,
            );

            // 2. Selling Queue white card with soft multi-layer elevation shadow
            let card_l = cx - card_w * 0.5;
            let card_t = top_y + mark_sz + brand_gap;
            let card_r = card_l + card_w;
            let card_b = card_t + card_h;
            let card_rad = 14.0 * k;
            let card_dim = if is_error { 0.50 } else { 1.0 };

            // Matches `0 1px 2px rgba(18,21,40,.04), 0 12px 32px -14px rgba(18,21,40,.16)`
            // with smooth, band-free soft elevation falloff.
            for (inset_x, dy, spread_y, alpha) in [
                (14.0, 14.0, 6.0, 0.008_f32),
                (12.0, 12.0, 4.5, 0.011),
                (10.0, 10.0, 3.2, 0.013),
                (8.0, 8.0, 2.2, 0.015),
                (6.0, 6.0, 1.4, 0.016),
                (4.0, 4.2, 0.8, 0.016),
                (2.0, 2.5, 0.4, 0.015),
                (0.0, 1.0, 0.5, 0.022),
            ] {
                let ix = inset_x * k;
                let oy = dy * k;
                let sy = spread_y * k;
                fill_rrect(
                    card_l + ix,
                    card_t + oy,
                    card_r - ix,
                    card_b + oy + sy,
                    card_rad + sy * 0.35,
                    rgba(0x12, 0x15, 0x28, alpha * card_dim),
                );
            }

            let card_bg = if is_error {
                with_alpha(COL_CARD, 0.72)
            } else {
                COL_CARD
            };
            fill_rrect(card_l, card_t, card_r, card_b, card_rad, card_bg);
            brush.SetColor(&with_alpha(COL_BORDER, card_dim));
            rt.DrawRoundedRectangle(
                &D2D1_ROUNDED_RECT {
                    rect: rect_f(card_l + 0.5, card_t + 0.5, card_r - 0.5, card_b - 0.5),
                    radiusX: card_rad,
                    radiusY: card_rad,
                },
                brush,
                (1.0 * k).max(1.0),
                None,
            );

            let pad_l = card_l + 22.0 * k;
            let pad_t = card_t + 16.0 * k;
            let pad_r = card_r - 26.0 * k;

            // Card header: title + subtitle
            let head_h = 18.0 * k;
            draw_text_str(
                "Selling queue",
                &typo.head_title,
                pad_l,
                pad_t,
                pad_l + typo.head_title_w + 16.0 * k,
                pad_t + head_h,
                with_alpha(COL_INK, card_dim),
            );
            draw_text_str(
                " · one town & SKU, earliest expiry first",
                &typo.head_sub,
                pad_l + typo.head_title_w,
                pad_t,
                pad_r - 260.0 * k,
                pad_t + head_h,
                with_alpha(COL_MUTED, card_dim),
            );

            // Right-aligned legend (measured dynamically for exact spacing)
            let leg_items: [(&str, D2D1_COLOR_F, f32, bool, f32); 4] = [
                ("Run rate", COL_ACCENT, 1.0, true, typo.legend_widths[0]),
                ("Stock", COL_INK, 1.0, false, typo.legend_widths[1]),
                ("Exposure", COL_EXP, frame.legend_exp_alpha, false, typo.legend_widths[2]),
                ("LND FC", COL_LND, frame.legend_lnd_alpha, false, typo.legend_widths[3]),
            ];
            let icon_gap = 6.0 * k;
            let item_gap = 16.0 * k;
            let swatch_w_circle = 9.0 * k;
            let swatch_w_bar = 14.0 * k;
            let total_leg_w: f32 = leg_items
                .iter()
                .enumerate()
                .map(|(idx, &(_, _, _, is_circle, tw))| {
                    let iw = if is_circle { swatch_w_circle } else { swatch_w_bar };
                    iw + icon_gap + tw + if idx < 3 { item_gap } else { 0.0 }
                })
                .sum();
            let mut lx = pad_r - total_leg_w;
            let leg_cy = pad_t + head_h * 0.5;
            for (label, col, alpha, is_circle, tw) in leg_items {
                let a = alpha * card_dim;
                if is_circle {
                    let r = 3.5 * k;
                    let stroke = (2.0 * k).max(1.2);
                    let ell = D2D1_ELLIPSE {
                        point: vec2(lx + swatch_w_circle * 0.5, leg_cy),
                        radiusX: r,
                        radiusY: r,
                    };
                    brush.SetColor(&with_alpha(COL_CARD, a));
                    rt.FillEllipse(&ell, brush);
                    brush.SetColor(&with_alpha(col, a));
                    rt.DrawEllipse(&ell, brush, stroke, None);
                    draw_text_str(
                        label,
                        &typo.legend,
                        lx + swatch_w_circle + icon_gap,
                        pad_t,
                        lx + swatch_w_circle + icon_gap + tw + 8.0 * k,
                        pad_t + head_h,
                        with_alpha(COL_INK2, a),
                    );
                    lx += swatch_w_circle + icon_gap + tw + item_gap;
                } else {
                    let sh = 6.0 * k;
                    fill_rrect(
                        lx,
                        leg_cy - sh * 0.5,
                        lx + swatch_w_bar,
                        leg_cy + sh * 0.5,
                        2.0 * k,
                        with_alpha(col, a),
                    );
                    draw_text_str(
                        label,
                        &typo.legend,
                        lx + swatch_w_bar + icon_gap,
                        pad_t,
                        lx + swatch_w_bar + icon_gap + tw + 8.0 * k,
                        pad_t + head_h,
                        with_alpha(COL_INK2, a),
                    );
                    lx += swatch_w_bar + icon_gap + tw + item_gap;
                }
            }

            // 3. Plot area (pure sub-pixel floats!)
            let plot_x = pad_l;
            let plot_y = pad_t + 22.0 * k;
            let px_x = |u: f32| plot_x + (LANE_X + u) * k;
            let px_y = |v: f32| plot_y + v * k;

            // Axis line + separator line
            let hair = (1.0 * k).max(1.0);
            fill_rect(
                px_x(0.0),
                px_y(AXIS_Y),
                px_x(640.0),
                px_y(AXIS_Y) + hair,
                with_alpha(COL_BORDER, card_dim),
            );
            fill_rect(
                px_x(SEP_X),
                px_y(4.0),
                px_x(SEP_X) + hair,
                px_y(162.0),
                with_alpha(COL_SEP, card_dim),
            );

            // Axis ticks and labels
            for (idx, (label, x_off)) in AXIS_TICKS.iter().enumerate() {
                let tx = px_x(*x_off);
                fill_rect(
                    tx,
                    px_y(AXIS_Y),
                    tx + hair,
                    px_y(AXIS_Y + 4.0),
                    with_alpha(COL_AXIS_TICK, card_dim),
                );
                if idx == 0 {
                    draw_text_str(
                        label,
                        &typo.mono_axis_left,
                        tx,
                        px_y(AXIS_Y + 6.0),
                        tx + 56.0 * k,
                        px_y(AXIS_Y + 20.0),
                        with_alpha(COL_AXIS, card_dim),
                    );
                } else {
                    draw_text_str(
                        label,
                        &typo.mono_axis_center,
                        tx - 24.0 * k,
                        px_y(AXIS_Y + 6.0),
                        tx + 24.0 * k,
                        px_y(AXIS_Y + 20.0),
                        with_alpha(COL_AXIS, card_dim),
                    );
                }
            }

            // Top column & threshold labels above Batch 1
            let top_lbl_t = px_y(4.0);
            let top_lbl_b = px_y(18.0);
            draw_text_str(
                "300 d",
                &typo.mono_sm_center,
                px_x(220.0) - 28.0 * k,
                top_lbl_t,
                px_x(220.0) + 28.0 * k,
                top_lbl_b,
                with_alpha(COL_EXP_TEXT, card_dim),
            );
            draw_text_str(
                "90 d",
                &typo.mono_sm_center,
                px_x(346.0) - 24.0 * k,
                top_lbl_t,
                px_x(346.0) + 24.0 * k,
                top_lbl_b,
                with_alpha(COL_LND, card_dim),
            );
            draw_text_str(
                "expiry",
                &typo.mono_sm_center,
                px_x(400.0) - 28.0 * k,
                top_lbl_t,
                px_x(400.0) + 28.0 * k,
                top_lbl_b,
                with_alpha(COL_MUTED, card_dim),
            );
            draw_text_str(
                "Stock",
                &typo.mono_sm_left,
                px_x(RES_X),
                top_lbl_t,
                px_x(RES_X + 56.0),
                top_lbl_b,
                with_alpha(COL_MUTED, card_dim),
            );
            draw_text_str(
                "Exposure",
                &typo.mono_sm_right,
                px_x(RES_X + 56.0),
                top_lbl_t,
                px_x(RES_X + 114.0),
                top_lbl_b,
                with_alpha(COL_MUTED, card_dim),
            );
            draw_text_str(
                "LND FC",
                &typo.mono_sm_right,
                px_x(RES_X + 114.0),
                top_lbl_t,
                px_x(RES_X + 172.0),
                top_lbl_b,
                with_alpha(COL_MUTED, card_dim),
            );

            // 4 Batch rows
            for (i, spec) in BATCHES.iter().enumerate() {
                let bf = frame.batches[i];
                let ry = px_y(spec.y);

                // Row label
                draw_text_str(
                    spec.label,
                    &typo.mono_lab,
                    plot_x,
                    ry - 9.0 * k,
                    px_x(-14.0),
                    ry + 9.0 * k,
                    with_alpha(COL_MUTED, card_dim),
                );

                // Track line (Batch 4 fades smoothly to transparent at right edge)
                let trk_l = px_x(0.0);
                let trk_r = px_x(spec.track_w);
                let trk_h = (2.0 * k).max(1.5);
                if i == 3 {
                    dev.batch4_track_brush.SetStartPoint(vec2(trk_l, ry));
                    dev.batch4_track_brush.SetEndPoint(vec2(trk_r, ry));
                    dev.batch4_track_brush.SetOpacity(card_dim);
                    rt.FillRoundedRectangle(
                        &D2D1_ROUNDED_RECT {
                            rect: rect_f(trk_l, ry - trk_h * 0.5, trk_r, ry + trk_h * 0.5),
                            radiusX: trk_h * 0.5,
                            radiusY: trk_h * 0.5,
                        },
                        &dev.batch4_track_brush,
                    );
                } else {
                    fill_rrect(
                        trk_l,
                        ry - trk_h * 0.5,
                        trk_r,
                        ry + trk_h * 0.5,
                        trk_h * 0.5,
                        with_alpha(COL_TRACK, card_dim),
                    );
                }

                // Threshold ticks
                let tk_w = (2.0 * k).max(1.5);
                if let Some(t3) = spec.tick_300 {
                    fill_rrect(
                        px_x(t3),
                        ry - 10.0 * k,
                        px_x(t3) + tk_w,
                        ry + 10.0 * k,
                        tk_w * 0.5,
                        with_alpha(COL_EXP, card_dim),
                    );
                }
                if let Some(t9) = spec.tick_90 {
                    fill_rrect(
                        px_x(t9),
                        ry - 10.0 * k,
                        px_x(t9) + tk_w,
                        ry + 10.0 * k,
                        tk_w * 0.5,
                        with_alpha(COL_LND, card_dim),
                    );
                }
                if let Some(tx) = spec.tick_exp {
                    fill_rrect(
                        px_x(tx),
                        ry - 5.0 * k,
                        px_x(tx) + tk_w,
                        ry + 5.0 * k,
                        tk_w * 0.5,
                        with_alpha(COL_AXIS, card_dim),
                    );
                }

                // Animated stock/exposure/LND bar clipped cleanly inside its rounded corners
                let cur_w = spec.bar_w * bf.scale_x;
                let bar_a = bf.bar_alpha * card_dim;
                if cur_w > 0.5 && bar_a > 0.01 {
                    let bl = px_x(spec.bar_x);
                    let br = px_x(spec.bar_x + cur_w);
                    let bt = ry - 6.0 * k;
                    let bb = ry + 6.0 * k;
                    let rad = (3.0 * k).min((br - bl) * 0.5);
                    let bar_rect = rect_f(bl, bt, br, bb);

                    with_rounded_clip(d2d, rt, &dev.layer, bar_rect, rad, || {
                        // Ghost base revealed as live stock drains
                        fill_rect(bl, bt, br, bb, with_alpha(COL_GHOST, bar_a));
                        if let Some(exp_off) = spec.exp_offset {
                            let gp_l = px_x(spec.bar_x + exp_off * bf.scale_x);
                            if br > gp_l {
                                fill_rect(gp_l, bt, br, bb, with_alpha(COL_GHOST_PINK, bar_a));
                            }
                        }

                        // Live undrained portion (`clip-path: inset(0 0 0 drain_px)`)
                        let live_start = bf.drain_px.min(cur_w);
                        if cur_w - live_start > 0.25 {
                            let ll = px_x(spec.bar_x + live_start);
                            rt.PushAxisAlignedClip(
                                &rect_f(ll, bt, br, bb),
                                D2D1_ANTIALIAS_MODE_PER_PRIMITIVE,
                            );
                            fill_rect(bl, bt, br, bb, with_alpha(COL_INK, bar_a));
                            if let Some(exp_off) = spec.exp_offset {
                                if bf.exp_alpha > 0.01 {
                                    let el = px_x(spec.bar_x + exp_off * bf.scale_x);
                                    if br > el {
                                        fill_rect(
                                            el,
                                            bt,
                                            br,
                                            bb,
                                            with_alpha(COL_EXP, bf.exp_alpha * bar_a),
                                        );
                                    }
                                }
                            }
                            if let Some(lnd_off) = spec.lnd_offset {
                                if bf.lnd_alpha > 0.01 {
                                    let lndl = px_x(spec.bar_x + lnd_off * bf.scale_x);
                                    if br > lndl {
                                        fill_rect(
                                            lndl,
                                            bt,
                                            br,
                                            bb,
                                            with_alpha(COL_LND, bf.lnd_alpha * bar_a),
                                        );
                                    }
                                }
                            }
                            rt.PopAxisAlignedClip();
                        }
                    });
                }

                // Right-hand result mini-bar (rounded-clipped!) + percentages
                let ra = bf.res_alpha * card_dim;
                if ra > 0.01 {
                    let rx = px_x(RES_X + bf.res_dx);
                    let mb_w = 56.0 * k;
                    let mb_h = 8.0 * k;
                    let mb_t = ry - mb_h * 0.5;
                    let mb_b = ry + mb_h * 0.5;
                    let mb_rect = rect_f(rx, mb_t, rx + mb_w, mb_b);
                    with_rounded_clip(d2d, rt, &dev.layer, mb_rect, 2.0 * k, || {
                        fill_rect(rx, mb_t, rx + mb_w, mb_b, with_alpha(COL_INK, ra));
                        if spec.mini_exp_frac < 1.0 {
                            let ex_l = rx + mb_w * spec.mini_exp_frac;
                            fill_rect(ex_l, mb_t, rx + mb_w, mb_b, with_alpha(COL_EXP, ra));
                        }
                        if spec.mini_lnd_frac < 1.0 {
                            let ld_l = rx + mb_w * spec.mini_lnd_frac;
                            fill_rect(ld_l, mb_t, rx + mb_w, mb_b, with_alpha(COL_LND, ra));
                        }
                    });

                    let (exp_fmt, exp_col) = if spec.res_exp_accent {
                        (&typo.mono_res_bold, COL_EXP_TEXT)
                    } else {
                        (&typo.mono_res_reg, COL_AXIS)
                    };
                    let (lnd_fmt, lnd_col) = if spec.res_lnd_accent {
                        (&typo.mono_res_bold, COL_LND)
                    } else {
                        (&typo.mono_res_reg, COL_AXIS)
                    };
                    draw_text_str(
                        spec.res_exp_text,
                        exp_fmt,
                        rx + mb_w,
                        ry - 9.0 * k,
                        rx + mb_w + 58.0 * k,
                        ry + 9.0 * k,
                        with_alpha(exp_col, ra),
                    );
                    draw_text_str(
                        spec.res_lnd_text,
                        lnd_fmt,
                        rx + mb_w + 58.0 * k,
                        ry - 9.0 * k,
                        rx + mb_w + 116.0 * k,
                        ry + 9.0 * k,
                        with_alpha(lnd_col, ra),
                    );
                }
            }

            // 4. Expanding antialiased threshold pulse rings
            for pulse in frame.pulses {
                let pa = pulse.alpha * card_dim;
                if pa > 0.01 && pulse.radius > 0.5 {
                    let pcx = px_x(pulse.cx);
                    let pcy = px_y(pulse.cy);
                    let pr = pulse.radius * k;
                    let col = if pulse.is_lnd { COL_LND } else { COL_EXP };
                    brush.SetColor(&with_alpha(col, pa));
                    rt.DrawEllipse(
                        &D2D1_ELLIPSE {
                            point: vec2(pcx, pcy),
                            radiusX: pr,
                            radiusY: pr,
                        },
                        brush,
                        (2.0 * k).max(1.2),
                        None,
                    );
                }
            }

            // 5. Vertical gradient playhead line + antialiased knob with soft blue glow
            let pha = frame.playhead_alpha * card_dim;
            if pha > 0.01 {
                let px = px_x(frame.playhead_x);
                let py = px_y(frame.knob_y);
                let ln_t = px_y(6.0);
                let ln_b = px_y(162.0);
                let ln_half = (1.0 * k).max(0.8);

                dev.playhead_line_brush.SetStartPoint(vec2(px, ln_t));
                dev.playhead_line_brush.SetEndPoint(vec2(px, ln_b));
                dev.playhead_line_brush.SetOpacity(pha);
                rt.FillRectangle(
                    &rect_f(px - ln_half, ln_t, px + ln_half, ln_b),
                    &dev.playhead_line_brush,
                );

                // Soft blue shadow under knob (`0 1px 4px rgba(34,67,216,.35)`)
                for (extra_r, dy, a) in [(3.2, 1.5, 0.08_f32), (1.8, 1.2, 0.14), (0.6, 0.8, 0.16)] {
                    let sr = (7.0 + extra_r) * k;
                    brush.SetColor(&with_alpha(COL_ACCENT, a * pha));
                    rt.FillEllipse(
                        &D2D1_ELLIPSE {
                            point: vec2(px, py + dy * k),
                            radiusX: sr,
                            radiusY: sr,
                        },
                        brush,
                    );
                }

                // White fill + 3px `#2243d8` ring (outer diameter = 14px * k)
                let kr = 5.5 * k;
                let k_stroke = (3.0 * k).max(1.8);
                let knob = D2D1_ELLIPSE {
                    point: vec2(px, py),
                    radiusX: kr,
                    radiusY: kr,
                };
                brush.SetColor(&with_alpha(COL_CARD, pha));
                rt.FillEllipse(&knob, brush);
                brush.SetColor(&with_alpha(COL_ACCENT, pha));
                rt.DrawEllipse(&knob, brush, k_stroke, None);
            }

            // 6. Status line or Error panel below the card
            state.buttons = SplashButtons::default();
            if let Some(ref err) = state.error_text {
                let err_w = (600.0 * k).min(w - 48.0 * k).max(340.0 * k);
                let err_l = cx - err_w * 0.5;
                let err_t = card_b + 20.0 * k;
                let err_b = err_t + 96.0 * k;
                let err_rad = 10.0 * k;

                fill_rrect(err_l, err_t, err_l + err_w, err_b, err_rad, COL_ERR_BG);
                brush.SetColor(&COL_ERR_BORDER);
                rt.DrawRoundedRectangle(
                    &D2D1_ROUNDED_RECT {
                        rect: rect_f(err_l + 0.5, err_t + 0.5, err_l + err_w - 0.5, err_b - 0.5),
                        radiusX: err_rad,
                        radiusY: err_rad,
                    },
                    brush,
                    (1.0 * k).max(1.0),
                    None,
                );
                draw_text_str(
                    err,
                    &typo.error,
                    err_l + 16.0 * k,
                    err_t + 12.0 * k,
                    err_l + err_w - 16.0 * k,
                    err_b - 12.0 * k,
                    COL_ERR_TEXT,
                );

                let btn_t = err_b + 14.0 * k;
                let btn_h = 34.0 * k;
                let btn_rad = 8.0 * k;
                let retry_r = err_l + 108.0 * k;
                let log_l = retry_r + 10.0 * k;
                let log_r = log_l + 122.0 * k;

                state.buttons.retry = RECT {
                    left: err_l.round() as i32,
                    top: btn_t.round() as i32,
                    right: retry_r.round() as i32,
                    bottom: (btn_t + btn_h).round() as i32,
                };
                state.buttons.open_log = RECT {
                    left: log_l.round() as i32,
                    top: btn_t.round() as i32,
                    right: log_r.round() as i32,
                    bottom: (btn_t + btn_h).round() as i32,
                };

                fill_rrect(
                    err_l,
                    btn_t,
                    retry_r,
                    btn_t + btn_h,
                    btn_rad,
                    if state.hover_retry { COL_BTN_HOVER } else { COL_INK },
                );
                draw_text_str("Retry", &typo.button, err_l, btn_t, retry_r, btn_t + btn_h, COL_CARD);

                fill_rrect(
                    log_l,
                    btn_t,
                    log_r,
                    btn_t + btn_h,
                    btn_rad,
                    if state.hover_log { COL_BORDER } else { COL_CARD },
                );
                brush.SetColor(&COL_BORDER);
                rt.DrawRoundedRectangle(
                    &D2D1_ROUNDED_RECT {
                        rect: rect_f(log_l + 0.5, btn_t + 0.5, log_r - 0.5, btn_t + btn_h - 0.5),
                        radiusX: btn_rad,
                        radiusY: btn_rad,
                    },
                    brush,
                    (1.0 * k).max(1.0),
                    None,
                );
                draw_text_str("Open Logs", &typo.button, log_l, btn_t, log_r, btn_t + btn_h, COL_INK);
            } else {
                // Status message with 3 fixed-position blinking dots (never shifts horizontally)
                let clean = &typo.cached_status_str;
                let total_status_w = typo.cached_status_w + typo.dot_width * 3.0;
                let st_x = cx - total_status_w * 0.5;
                let st_t = card_b + 22.0 * k;
                let st_b = st_t + 26.0 * k;
                draw_text_str(
                    clean,
                    &typo.status,
                    st_x,
                    st_t,
                    st_x + typo.cached_status_w + 8.0 * k,
                    st_b,
                    COL_MUTED,
                );
                for (di, &dot_a) in frame.dot_alphas.iter().enumerate() {
                    let dx = st_x + typo.cached_status_w + (di as f32) * typo.dot_width;
                    draw_text_str(
                        ".",
                        &typo.status,
                        dx,
                        st_t,
                        dx + typo.dot_width + 4.0 * k,
                        st_b,
                        with_alpha(COL_MUTED, dot_a),
                    );
                }
            }

            rt.EndDraw(None, None)?;

            if let Some(hdc) = paint_hdc {
                let _ = BitBlt(
                    hdc,
                    0,
                    0,
                    w_u32 as i32,
                    h_u32 as i32,
                    Some(dev.backbuffer.mem_dc),
                    0,
                    0,
                    SRCCOPY,
                );
            } else {
                let win_dc = GetDC(Some(hwnd));
                if !win_dc.is_invalid() {
                    let _ = BitBlt(
                        win_dc,
                        0,
                        0,
                        w_u32 as i32,
                        h_u32 as i32,
                        Some(dev.backbuffer.mem_dc),
                        0,
                        0,
                        SRCCOPY,
                    );
                    let _ = ReleaseDC(Some(hwnd), win_dc);
                }
            }
            Ok(())
        }
    }
}

fn wide_no_nul(s: &str) -> Vec<u16> {
    s.encode_utf16().collect()
}

unsafe fn resolve_mono_family(dw: &IDWriteFactory) -> String {
    let mut collection: Option<IDWriteFontCollection> = None;
    if dw.GetSystemFontCollection(&mut collection, false).is_ok() {
        if let Some(coll) = collection {
            let name = wide("Cascadia Mono");
            let mut idx: u32 = 0;
            let mut exists = windows::core::BOOL(0);
            if coll
                .FindFamilyName(PCWSTR(name.as_ptr()), &mut idx, &mut exists)
                .is_ok()
                && exists.as_bool()
            {
                return "Cascadia Mono".to_string();
            }
        }
    }
    "Consolas".to_string()
}

unsafe fn build_logo_gold_geometry(d2d: &ID2D1Factory) -> windows::core::Result<ID2D1PathGeometry> {
    // Exact SVG path: `<path d="M7 14.5h13.5l-2.2 4H7z" fill="#F0AE3C"/>`
    let geom = d2d.CreatePathGeometry()?;
    let sink = geom.Open()?;
    sink.BeginFigure(vec2(7.0, 14.5), D2D1_FIGURE_BEGIN_FILLED);
    sink.AddLines(&[vec2(20.5, 14.5), vec2(18.3, 18.5), vec2(7.0, 18.5)]);
    sink.EndFigure(D2D1_FIGURE_END_CLOSED);
    sink.Close()?;
    Ok(geom)
}

unsafe fn make_text_format(
    dw: &IDWriteFactory,
    family: &str,
    weight: i32,
    size_px: f32,
    align: DWRITE_TEXT_ALIGNMENT,
    para: DWRITE_PARAGRAPH_ALIGNMENT,
    wrap: bool,
) -> windows::core::Result<IDWriteTextFormat> {
    let fam_w = wide(family);
    let loc_w = wide("en-US");
    let fmt = dw.CreateTextFormat(
        PCWSTR(fam_w.as_ptr()),
        None,
        DWRITE_FONT_WEIGHT(weight),
        DWRITE_FONT_STYLE_NORMAL,
        DWRITE_FONT_STRETCH_NORMAL,
        size_px,
        PCWSTR(loc_w.as_ptr()),
    )?;
    fmt.SetTextAlignment(align)?;
    fmt.SetParagraphAlignment(para)?;
    fmt.SetWordWrapping(if wrap {
        DWRITE_WORD_WRAPPING_WRAP
    } else {
        DWRITE_WORD_WRAPPING_NO_WRAP
    })?;
    Ok(fmt)
}

unsafe fn measure_width(dw: &IDWriteFactory, fmt: &IDWriteTextFormat, text: &str) -> f32 {
    if text.is_empty() {
        return 0.0;
    }
    let u16s = wide_no_nul(text);
    let Ok(layout) = dw.CreateTextLayout(&u16s, fmt, 4096.0, 256.0) else {
        return 0.0;
    };
    let mut m = DWRITE_TEXT_METRICS::default();
    if layout.GetMetrics(&mut m).is_ok() {
        m.widthIncludingTrailingWhitespace
    } else {
        0.0
    }
}

unsafe fn with_rounded_clip<F>(
    d2d: &ID2D1Factory,
    rt: &ID2D1DCRenderTarget,
    layer: &ID2D1Layer,
    rect: D2D_RECT_F,
    radius: f32,
    draw: F,
) where
    F: FnOnce(),
{
    let rrect = D2D1_ROUNDED_RECT {
        rect,
        radiusX: radius,
        radiusY: radius,
    };
    let Ok(geom) = d2d.CreateRoundedRectangleGeometry(&rrect) else {
        draw();
        return;
    };
    let mask: ID2D1Geometry = geom.into();
    let mut params = D2D1_LAYER_PARAMETERS {
        contentBounds: rect,
        geometricMask: ManuallyDrop::new(Some(mask)),
        maskAntialiasMode: D2D1_ANTIALIAS_MODE_PER_PRIMITIVE,
        maskTransform: IDENTITY_MATRIX,
        opacity: 1.0,
        opacityBrush: ManuallyDrop::new(None),
        layerOptions: D2D1_LAYER_OPTIONS_NONE,
    };
    rt.PushLayer(&params, layer);
    draw();
    rt.PopLayer();
    ManuallyDrop::drop(&mut params.geometricMask);
    ManuallyDrop::drop(&mut params.opacityBrush);
}

/// Minimal safety fallback if Direct2D fails to initialize (e.g., broken display driver).
fn paint_gdi_fallback(hdc: HDC, w: i32, h: i32, state: &mut SplashState) {
    unsafe {
        let bg_brush = CreateSolidBrush(COLORREF(0x00F8_F6F5));
        let rc = RECT {
            left: 0,
            top: 0,
            right: w,
            bottom: h,
        };
        FillRect(hdc, &rc, bg_brush);
        let _ = DeleteObject(HGDIOBJ(bg_brush.0));

        SetBkMode(hdc, TRANSPARENT);
        let msg = state
            .error_text
            .as_deref()
            .unwrap_or(state.status_text.as_str());
        SetTextColor(
            hdc,
            if state.error_text.is_some() {
                COLORREF(0x003A_2DC6)
            } else {
                COLORREF(0x0060_514B)
            },
        );
        let mut buf = wide(msg);
        let len = buf.len().saturating_sub(1);
        let pad_x = (w / 10).max(24);
        let mut trc = if state.error_text.is_some() {
            RECT {
                left: pad_x,
                top: (h / 2 - 110).max(24),
                right: (w - pad_x).max(pad_x + 120),
                bottom: (h / 2 + 10).max(100),
            }
        } else {
            rc
        };
        let fmt = if state.error_text.is_some() {
            (DT_CENTER | DT_WORDBREAK | DT_NOPREFIX).0
        } else {
            (DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX).0
        };
        DrawTextW(
            hdc,
            &mut buf[..len],
            &mut trc,
            windows::Win32::Graphics::Gdi::DRAW_TEXT_FORMAT(fmt),
        );

        if state.error_text.is_some() {
            let btn_w = 136;
            let btn_h = 38;
            let gap = 16;
            let total_w = btn_w * 2 + gap;
            let left = (w - total_w) / 2;
            let top = (h / 2 + 28).min((h - btn_h - 24).max(24));
            let retry_rc = RECT {
                left,
                top,
                right: left + btn_w,
                bottom: top + btn_h,
            };
            let log_rc = RECT {
                left: left + btn_w + gap,
                top,
                right: left + total_w,
                bottom: top + btn_h,
            };
            state.buttons.retry = retry_rc;
            state.buttons.open_log = log_rc;

            let retry_fill = CreateSolidBrush(COLORREF(if state.hover_retry {
                0x0054_3625
            } else {
                0x004A_2A1B
            }));
            FillRect(hdc, &retry_rc, retry_fill);
            let _ = DeleteObject(HGDIOBJ(retry_fill.0));
            SetTextColor(hdc, COLORREF(0x00FF_FFFF));
            let mut retry_txt = wide("Retry");
            let retry_len = retry_txt.len().saturating_sub(1);
            let mut r_draw = retry_rc;
            DrawTextW(
                hdc,
                &mut retry_txt[..retry_len],
                &mut r_draw,
                windows::Win32::Graphics::Gdi::DRAW_TEXT_FORMAT(
                    (DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX).0,
                ),
            );

            let log_fill = CreateSolidBrush(COLORREF(if state.hover_log {
                0x00F2_EDE9
            } else {
                0x00FF_FFFF
            }));
            let border = CreateSolidBrush(COLORREF(0x00CE_C6C0));
            FillRect(hdc, &log_rc, log_fill);
            FrameRect(hdc, &log_rc, border);
            let _ = DeleteObject(HGDIOBJ(log_fill.0));
            let _ = DeleteObject(HGDIOBJ(border.0));
            SetTextColor(hdc, COLORREF(0x002B_221E));
            let mut log_txt = wide("Open Logs");
            let log_len = log_txt.len().saturating_sub(1);
            let mut l_draw = log_rc;
            DrawTextW(
                hdc,
                &mut log_txt[..log_len],
                &mut l_draw,
                windows::Win32::Graphics::Gdi::DRAW_TEXT_FORMAT(
                    (DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX).0,
                ),
            );
        } else {
            state.buttons = Default::default();
        }
    }
}
