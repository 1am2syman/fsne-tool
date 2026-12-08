//! Double-buffered Win32 GDI Frame-1 Selling Queue splash screen in FSNE light mode.
//!
//! Renders FSNE's signature Selling Queue animation (`ui/boot_animation.html`) natively at 60 FPS
//! synchronously from Frame 1 (<5 ms) before WebView2 initializes, so there is never a blank frame
//! or double-splash jump. Also renders actionable startup errors with clickable Retry and Open Logs
//! buttons.

#![cfg(windows)]

use crate::animation::{evaluate_queue_frame, AXIS_TICKS, AXIS_Y, BATCHES, LANE_X, PLOT_H, PLOT_W, RES_X, SEP_X};
use crate::win_util::wide;
use std::time::Instant;
use windows::Win32::Foundation::{COLORREF, HWND, RECT};
use windows::Win32::Graphics::Gdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen, CreateSolidBrush,
    DeleteDC, DeleteObject, DrawTextW, Ellipse, FillRect, GetStockObject, RoundRect, SelectObject,
    SetBkMode, SetTextColor, CLEARTYPE_QUALITY, CLIP_DEFAULT_PRECIS, DEFAULT_CHARSET,
    DEFAULT_PITCH, DT_CENTER, DT_LEFT, DT_NOPREFIX, DT_RIGHT, DT_SINGLELINE, DT_VCENTER, DT_WORDBREAK,
    FF_MODERN, FF_SWISS, FW_BOLD, FW_MEDIUM, FW_NORMAL, FW_SEMIBOLD, HBRUSH, HDC, HGDIOBJ,
    NULL_BRUSH, NULL_PEN, OUT_DEFAULT_PRECIS, PS_SOLID, SRCCOPY, TRANSPARENT,
};
use windows::Win32::UI::HiDpi::GetDpiForWindow;
use windows::Win32::UI::WindowsAndMessaging::GetClientRect;

const fn rgb(r: u8, g: u8, b: u8) -> COLORREF {
    COLORREF((r as u32) | ((g as u32) << 8) | ((b as u32) << 16))
}

fn blend(bg: COLORREF, fg: COLORREF, alpha: f32) -> COLORREF {
    let a = alpha.clamp(0.0, 1.0);
    let mix = |b: u32, f: u32| -> u8 { ((b as f32) * (1.0 - a) + (f as f32) * a).round() as u8 };
    rgb(
        mix(bg.0 & 0xFF, fg.0 & 0xFF),
        mix((bg.0 >> 8) & 0xFF, (fg.0 >> 8) & 0xFF),
        mix((bg.0 >> 16) & 0xFF, (fg.0 >> 16) & 0xFF),
    )
}

const COL_BG: COLORREF = rgb(0xF5, 0xF6, 0xF8); // #f5f6f8
const COL_CARD: COLORREF = rgb(0xFF, 0xFF, 0xFF); // #ffffff
const COL_BORDER: COLORREF = rgb(0xE3, 0xE6, 0xED); // #e3e6ed
const COL_SHADOW: COLORREF = rgb(0xE8, 0xEB, 0xF2);
const COL_SEP: COLORREF = rgb(0xEE, 0xF0, 0xF4); // #eef0f4
const COL_TRACK: COLORREF = rgb(0xE8, 0xEB, 0xF2); // #e8ebf2
const COL_GHOST: COLORREF = rgb(0xE3, 0xE7, 0xEF); // #e3e7ef
const COL_GHOST_PINK: COLORREF = rgb(0xF8, 0xD2, 0xD7); // #f8d2d7
const COL_MARK_BG: COLORREF = rgb(0x12, 0x15, 0x28); // #121528
const COL_GOLD: COLORREF = rgb(0xF0, 0xAE, 0x3C); // #F0AE3C
const COL_GREEN: COLORREF = rgb(0x4C, 0xC2, 0x7A); // #4cc27a
const COL_INK: COLORREF = rgb(0x14, 0x16, 0x1B); // #14161b
const COL_INK2: COLORREF = rgb(0x4B, 0x51, 0x60); // #4b5160
const COL_MUTED: COLORREF = rgb(0x84, 0x8B, 0x9A); // #848b9a
const COL_AXIS: COLORREF = rgb(0x9A, 0xA1, 0xB1); // #9aa1b1
const COL_AXIS_TICK: COLORREF = rgb(0xCD, 0xD2, 0xDF); // #cdd2df
const COL_EXP: COLORREF = rgb(0xEE, 0x8B, 0x96); // #ee8b96
const COL_EXP_TEXT: COLORREF = rgb(0xD0, 0x47, 0x5A); // #d0475a
const COL_LND: COLORREF = rgb(0xB0, 0x1F, 0x2C); // #b01f2c
const COL_ACCENT: COLORREF = rgb(0x22, 0x43, 0xD8); // #2243d8
const COL_ERR_TEXT: COLORREF = rgb(0xC6, 0x2D, 0x3A); // #c62d3a
const COL_ERR_BG: COLORREF = rgb(0xFD, 0xF1, 0xF2); // #fdf1f2
const COL_ERR_BORDER: COLORREF = rgb(0xE8, 0xBF, 0xC6); // #e8bfc6
const COL_BTN_HOVER: COLORREF = rgb(0x27, 0x2C, 0x3B); // #272c3b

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

struct GdiObj(HGDIOBJ);
impl Drop for GdiObj {
    fn drop(&mut self) {
        if !self.0.is_invalid() && !self.0.0.is_null() {
            unsafe {
                let _ = DeleteObject(self.0);
            }
        }
    }
}

unsafe fn make_font(px: i32, weight: i32, family: &str, mono: bool) -> GdiObj {
    let face = wide(family);
    GdiObj(HGDIOBJ(
        CreateFontW(
            -px.max(8),
            0,
            0,
            0,
            weight,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY,
            (DEFAULT_PITCH.0 | if mono { FF_MODERN.0 } else { FF_SWISS.0 }) as u32,
            windows::core::PCWSTR(face.as_ptr()),
        )
        .0,
    ))
}

unsafe fn fill_rect_col(hdc: HDC, l: i32, t: i32, r: i32, b: i32, col: COLORREF) {
    if r <= l || b <= t {
        return;
    }
    let brush = GdiObj(HGDIOBJ(CreateSolidBrush(col).0));
    let rc = RECT {
        left: l,
        top: t,
        right: r,
        bottom: b,
    };
    FillRect(hdc, &rc, HBRUSH(brush.0 .0));
}

unsafe fn round_rect_fill(hdc: HDC, l: i32, t: i32, r: i32, b: i32, rad: i32, col: COLORREF) {
    if r <= l || b <= t {
        return;
    }
    let brush = GdiObj(HGDIOBJ(CreateSolidBrush(col).0));
    let null_pen = GetStockObject(NULL_PEN);
    let old_b = SelectObject(hdc, brush.0);
    let old_p = SelectObject(hdc, null_pen);
    let _ = RoundRect(hdc, l, t, r + 1, b + 1, rad * 2, rad * 2);
    let _ = SelectObject(hdc, old_p);
    let _ = SelectObject(hdc, old_b);
}

unsafe fn draw_text(hdc: HDC, text: &str, l: i32, t: i32, r: i32, b: i32, col: COLORREF, flags: u32) {
    SetTextColor(hdc, col);
    let mut buf = wide(text);
    let len = buf.len().saturating_sub(1);
    let mut rc = RECT {
        left: l,
        top: t,
        right: r,
        bottom: b,
    };
    DrawTextW(
        hdc,
        &mut buf[..len],
        &mut rc,
        windows::Win32::Graphics::Gdi::DRAW_TEXT_FORMAT(flags | DT_NOPREFIX.0),
    );
}

pub fn paint_splash(hwnd: HWND, hdc: HDC, state: &mut SplashState) {
    let mut rc = RECT::default();
    unsafe {
        let _ = GetClientRect(hwnd, &mut rc);
    }
    let w = (rc.right - rc.left).max(1);
    let h = (rc.bottom - rc.top).max(1);
    let dpi = {
        let d = unsafe { GetDpiForWindow(hwnd) };
        if d == 0 { 96 } else { d }
    };
    let dpi_scale = dpi as f32 / 96.0;

    // Match ui/boot_animation.html responsive zoom while ensuring the 960px card fits cleanly.
    let base_zoom = if w as f32 >= 1700.0 * dpi_scale && h as f32 >= 900.0 * dpi_scale {
        1.32
    } else if w as f32 >= 1300.0 * dpi_scale && h as f32 >= 740.0 * dpi_scale {
        1.16
    } else {
        1.0
    };
    let fit_w = (w as f32 - 48.0 * dpi_scale).max(400.0) / 964.0;
    let fit_h = (h as f32 - 80.0 * dpi_scale).max(320.0) / (if state.error_text.is_some() { 540.0 } else { 420.0 });
    let k = (base_zoom * dpi_scale).min(fit_w).min(fit_h).max(0.55);
    let sc = |v: f32| -> i32 { (v * k).round() as i32 };

    let elapsed = state
        .paused_elapsed
        .unwrap_or_else(|| state.started.elapsed().as_secs_f32());
    let frame = evaluate_queue_frame(elapsed);
    let is_error = state.error_text.is_some();

    unsafe {
        let mem_dc = CreateCompatibleDC(Some(hdc));
        let bmp = CreateCompatibleBitmap(hdc, w, h);
        let old_bmp = SelectObject(mem_dc, HGDIOBJ(bmp.0));

        // 1. Canvas fill (#f5f6f8)
        fill_rect_col(mem_dc, 0, 0, w, h, COL_BG);
        SetBkMode(mem_dc, TRANSPARENT);

        let card_w = sc(PLOT_W + 48.0);
        let card_h = sc(PLOT_H + 58.0);
        let brand_h = sc(64.0);
        let brand_gap = sc(28.0);
        let bottom_h = if is_error { sc(168.0) } else { sc(52.0) };
        let total_h = brand_h + brand_gap + card_h + bottom_h;

        let cx = w / 2;
        let top_y = ((h - total_h) / 2).max(sc(20.0));

        // Fonts
        let font_brand = make_font(sc(34.0), FW_BOLD.0 as i32, "Segoe UI", false);
        let font_head_b = make_font(sc(12.5), FW_SEMIBOLD.0 as i32, "Segoe UI", false);
        let font_head_m = make_font(sc(12.0), FW_NORMAL.0 as i32, "Segoe UI", false);
        let font_leg = make_font(sc(11.5), FW_NORMAL.0 as i32, "Segoe UI", false);
        let font_mono_lab = make_font(sc(10.5), FW_MEDIUM.0 as i32, "Cascadia Mono", true);
        let font_mono_sm = make_font(sc(9.5), FW_MEDIUM.0 as i32, "Cascadia Mono", true);
        let font_mono_res = make_font(sc(11.0), FW_SEMIBOLD.0 as i32, "Cascadia Mono", true);
        let font_status = make_font(sc(15.0), FW_NORMAL.0 as i32, "Segoe UI", false);
        let font_btn = make_font(sc(13.0), FW_SEMIBOLD.0 as i32, "Segoe UI", false);

        // 2. Brand header: FSNE square mark + "FSNE" wordmark
        let mark_sz = sc(60.0);
        let word_w = sc(124.0);
        let gap = sc(18.0);
        let mark_x = cx - (mark_sz + gap + word_w) / 2;
        let mark_y = top_y;

        // Subtle drop shadow under mark
        round_rect_fill(
            mem_dc,
            mark_x,
            mark_y + sc(3.0),
            mark_x + mark_sz,
            mark_y + mark_sz + sc(3.0),
            sc(14.0),
            blend(COL_BG, COL_MARK_BG, 0.14),
        );
        round_rect_fill(mem_dc, mark_x, mark_y, mark_x + mark_sz, mark_y + mark_sz, sc(14.0), COL_MARK_BG);
        let fx = |u: f32| mark_x + ((u * mark_sz as f32) / 32.0).round() as i32;
        let fy = |v: f32| mark_y + ((v * mark_sz as f32) / 32.0).round() as i32;
        round_rect_fill(mem_dc, fx(7.0), fy(7.0), fx(25.0), fy(11.0), sc(2.5), COL_CARD);
        round_rect_fill(mem_dc, fx(7.0), fy(11.0), fx(11.5), fy(25.0), sc(2.5), COL_CARD);
        round_rect_fill(mem_dc, fx(7.0), fy(14.5), fx(19.5), fy(18.5), sc(2.0), COL_GOLD);
        round_rect_fill(mem_dc, fx(20.0), fy(20.0), fx(25.0), fy(25.0), sc(4.0), COL_GREEN);

        let old_font = SelectObject(mem_dc, font_brand.0);
        draw_text(
            mem_dc,
            "F S N E",
            mark_x + mark_sz + gap,
            mark_y,
            mark_x + mark_sz + gap + word_w + sc(32.0),
            mark_y + mark_sz,
            COL_INK,
            (DT_LEFT | DT_VCENTER | DT_SINGLELINE).0,
        );

        // 3. Selling Queue white card
        let card_l = cx - card_w / 2;
        let card_t = top_y + brand_h + brand_gap;
        let card_r = card_l + card_w;
        let card_b = card_t + card_h;
        let card_dim = if is_error { 0.50 } else { 1.0 };

        // Soft shadow behind card
        round_rect_fill(
            mem_dc,
            card_l + sc(2.0),
            card_t + sc(6.0),
            card_r - sc(2.0),
            card_b + sc(6.0),
            sc(14.0),
            COL_SHADOW,
        );

        let card_bg = if is_error {
            blend(COL_BG, COL_CARD, 0.72)
        } else {
            COL_CARD
        };
        let card_brush = GdiObj(HGDIOBJ(CreateSolidBrush(card_bg).0));
        let card_pen = GdiObj(HGDIOBJ(CreatePen(PS_SOLID, 1, COL_BORDER).0));
        let old_b = SelectObject(mem_dc, card_brush.0);
        let old_p = SelectObject(mem_dc, card_pen.0);
        let _ = RoundRect(mem_dc, card_l, card_t, card_r, card_b, sc(26.0), sc(26.0));
        let _ = SelectObject(mem_dc, old_p);
        let _ = SelectObject(mem_dc, old_b);

        let pad_l = card_l + sc(22.0);
        let pad_t = card_t + sc(16.0);
        let pad_r = card_r - sc(26.0);

        // Card header: title + subtitle + legend
        SelectObject(mem_dc, font_head_b.0);
        draw_text(
            mem_dc,
            "Selling queue",
            pad_l,
            pad_t,
            pad_l + sc(110.0),
            pad_t + sc(18.0),
            blend(card_bg, COL_INK, card_dim),
            (DT_LEFT | DT_VCENTER | DT_SINGLELINE).0,
        );
        SelectObject(mem_dc, font_head_m.0);
        draw_text(
            mem_dc,
            "· one town & SKU, earliest expiry first",
            pad_l + sc(94.0),
            pad_t,
            pad_l + sc(410.0),
            pad_t + sc(18.0),
            blend(card_bg, COL_MUTED, card_dim),
            (DT_LEFT | DT_VCENTER | DT_SINGLELINE).0,
        );

        // Legend (right-aligned inside card header)
        SelectObject(mem_dc, font_leg.0);
        let leg_y = pad_t + sc(9.0);
        let draw_leg_swatch = |lx: i32, text: &str, col: COLORREF, alpha: f32, is_circle: bool| -> i32 {
            let a = alpha * card_dim;
            let text_col = blend(card_bg, COL_INK2, a);
            if is_circle {
                let r = sc(4.5).max(3);
                let pen = GdiObj(HGDIOBJ(CreatePen(PS_SOLID, sc(2.0).max(1), blend(card_bg, col, a)).0));
                let br = GdiObj(HGDIOBJ(CreateSolidBrush(card_bg).0));
                let ob = SelectObject(mem_dc, br.0);
                let op = SelectObject(mem_dc, pen.0);
                let _ = Ellipse(mem_dc, lx, leg_y - r, lx + r * 2, leg_y + r);
                let _ = SelectObject(mem_dc, op);
                let _ = SelectObject(mem_dc, ob);
                draw_text(
                    mem_dc,
                    text,
                    lx + r * 2 + sc(6.0),
                    pad_t,
                    lx + sc(84.0),
                    pad_t + sc(18.0),
                    text_col,
                    (DT_LEFT | DT_VCENTER | DT_SINGLELINE).0,
                );
                lx + sc(78.0)
            } else {
                let sw = sc(14.0);
                let sh = sc(6.0).max(3);
                round_rect_fill(
                    mem_dc,
                    lx,
                    leg_y - sh / 2,
                    lx + sw,
                    leg_y + sh / 2,
                    sc(2.0),
                    blend(card_bg, col, a),
                );
                draw_text(
                    mem_dc,
                    text,
                    lx + sw + sc(6.0),
                    pad_t,
                    lx + sc(90.0),
                    pad_t + sc(18.0),
                    text_col,
                    (DT_LEFT | DT_VCENTER | DT_SINGLELINE).0,
                );
                lx + sc(76.0)
            }
        };
        let mut lx = pad_r - sc(312.0);
        lx = draw_leg_swatch(lx, "Run rate", COL_ACCENT, 1.0, true);
        lx = draw_leg_swatch(lx, "Stock", COL_INK, 1.0, false);
        lx = draw_leg_swatch(lx, "Exposure", COL_EXP, frame.legend_exp_alpha, false);
        let _ = draw_leg_swatch(lx + sc(10.0), "LND FC", COL_LND, frame.legend_lnd_alpha, false);

        // Plot coordinate origin
        let plot_x = pad_l;
        let plot_y = pad_t + sc(26.0);
        let lx_px = |u: f32| plot_x + sc(LANE_X + u);
        let ly_px = |v: f32| plot_y + sc(v);

        // Axis line + separator line
        fill_rect_col(
            mem_dc,
            lx_px(0.0),
            ly_px(AXIS_Y),
            lx_px(640.0),
            ly_px(AXIS_Y) + sc(1.0).max(1),
            blend(card_bg, COL_BORDER, card_dim),
        );
        fill_rect_col(
            mem_dc,
            lx_px(SEP_X),
            ly_px(4.0),
            lx_px(SEP_X) + sc(1.0).max(1),
            ly_px(162.0),
            blend(card_bg, COL_SEP, card_dim),
        );

        // Axis ticks and labels
        SelectObject(mem_dc, font_mono_sm.0);
        for (idx, (label, x_off)) in AXIS_TICKS.iter().enumerate() {
            let tx = lx_px(*x_off);
            fill_rect_col(
                mem_dc,
                tx,
                ly_px(AXIS_Y),
                tx + sc(1.0).max(1),
                ly_px(AXIS_Y + 4.0),
                blend(card_bg, COL_AXIS_TICK, card_dim),
            );
            if idx == 0 {
                draw_text(
                    mem_dc,
                    label,
                    tx,
                    ly_px(AXIS_Y + 6.0),
                    tx + sc(56.0),
                    ly_px(AXIS_Y + 20.0),
                    blend(card_bg, COL_AXIS, card_dim),
                    (DT_LEFT | DT_SINGLELINE).0,
                );
            } else {
                draw_text(
                    mem_dc,
                    label,
                    tx - sc(24.0),
                    ly_px(AXIS_Y + 6.0),
                    tx + sc(24.0),
                    ly_px(AXIS_Y + 20.0),
                    blend(card_bg, COL_AXIS, card_dim),
                    (DT_CENTER | DT_SINGLELINE).0,
                );
            }
        }

        // Top column & threshold labels above Batch 1
        draw_text(
            mem_dc,
            "300 d",
            lx_px(219.0) - sc(28.0),
            ly_px(4.0),
            lx_px(219.0) + sc(28.0),
            ly_px(18.0),
            blend(card_bg, COL_EXP_TEXT, card_dim),
            (DT_CENTER | DT_SINGLELINE).0,
        );
        draw_text(
            mem_dc,
            "90 d",
            lx_px(345.0) - sc(24.0),
            ly_px(4.0),
            lx_px(345.0) + sc(24.0),
            ly_px(18.0),
            blend(card_bg, COL_LND, card_dim),
            (DT_CENTER | DT_SINGLELINE).0,
        );
        draw_text(
            mem_dc,
            "expiry",
            lx_px(399.0) - sc(28.0),
            ly_px(4.0),
            lx_px(399.0) + sc(28.0),
            ly_px(18.0),
            blend(card_bg, COL_MUTED, card_dim),
            (DT_CENTER | DT_SINGLELINE).0,
        );
        draw_text(
            mem_dc,
            "Stock",
            lx_px(RES_X),
            ly_px(4.0),
            lx_px(RES_X + 56.0),
            ly_px(18.0),
            blend(card_bg, COL_MUTED, card_dim),
            (DT_LEFT | DT_SINGLELINE).0,
        );
        draw_text(
            mem_dc,
            "Exposure",
            lx_px(RES_X + 56.0),
            ly_px(4.0),
            lx_px(RES_X + 114.0),
            ly_px(18.0),
            blend(card_bg, COL_MUTED, card_dim),
            (DT_RIGHT | DT_SINGLELINE).0,
        );
        draw_text(
            mem_dc,
            "LND FC",
            lx_px(RES_X + 114.0),
            ly_px(4.0),
            lx_px(RES_X + 172.0),
            ly_px(18.0),
            blend(card_bg, COL_MUTED, card_dim),
            (DT_RIGHT | DT_SINGLELINE).0,
        );

        // 4 Batch rows
        for (i, spec) in BATCHES.iter().enumerate() {
            let bf = frame.batches[i];
            let ry = ly_px(spec.y);

            // Row label
            SelectObject(mem_dc, font_mono_lab.0);
            draw_text(
                mem_dc,
                spec.label,
                plot_x,
                ry - sc(9.0),
                lx_px(-12.0),
                ry + sc(9.0),
                blend(card_bg, COL_MUTED, card_dim),
                (DT_RIGHT | DT_VCENTER | DT_SINGLELINE).0,
            );

            // Track line
            fill_rect_col(
                mem_dc,
                lx_px(0.0),
                ry - sc(1.0).max(1),
                lx_px(spec.track_w),
                ry + sc(1.0).max(1),
                blend(card_bg, COL_TRACK, card_dim),
            );

            // Threshold ticks
            if let Some(t3) = spec.tick_300 {
                fill_rect_col(
                    mem_dc,
                    lx_px(t3),
                    ry - sc(10.0),
                    lx_px(t3) + sc(2.0).max(2),
                    ry + sc(10.0),
                    blend(card_bg, COL_EXP, card_dim),
                );
            }
            if let Some(t9) = spec.tick_90 {
                fill_rect_col(
                    mem_dc,
                    lx_px(t9),
                    ry - sc(10.0),
                    lx_px(t9) + sc(2.0).max(2),
                    ry + sc(10.0),
                    blend(card_bg, COL_LND, card_dim),
                );
            }
            if let Some(tx) = spec.tick_exp {
                fill_rect_col(
                    mem_dc,
                    lx_px(tx),
                    ry - sc(5.0),
                    lx_px(tx) + sc(2.0).max(2),
                    ry + sc(5.0),
                    blend(card_bg, COL_AXIS, card_dim),
                );
            }

            // Animated stock/exposure/LND bar
            let cur_w = spec.bar_w * bf.scale_x;
            let bar_a = bf.bar_alpha * card_dim;
            if cur_w > 1.0 && bar_a > 0.02 {
                let bl = lx_px(spec.bar_x);
                let br = lx_px(spec.bar_x + cur_w);
                let bt = ry - sc(6.0);
                let bb = ry + sc(6.0);
                let rad = sc(3.0).max(2);

                // Ghost base (revealed as live stock drains)
                round_rect_fill(mem_dc, bl, bt, br, bb, rad, blend(card_bg, COL_GHOST, bar_a));
                if let Some(exp_off) = spec.exp_offset {
                    if cur_w > exp_off {
                        fill_rect_col(
                            mem_dc,
                            lx_px(spec.bar_x + exp_off),
                            bt,
                            br,
                            bb,
                            blend(card_bg, COL_GHOST_PINK, bar_a),
                        );
                    }
                }

                // Live undrained portion
                let live_start = bf.drain_px.min(cur_w);
                if cur_w - live_start > 0.8 {
                    let ll = lx_px(spec.bar_x + live_start);
                    round_rect_fill(mem_dc, ll, bt, br, bb, rad, blend(card_bg, COL_INK, bar_a));

                    if let Some(exp_off) = spec.exp_offset {
                        let exp_a = bf.exp_alpha * bar_a;
                        if exp_a > 0.02 && cur_w > exp_off {
                            let el = lx_px(spec.bar_x + exp_off.max(live_start));
                            if br > el {
                                fill_rect_col(
                                    mem_dc,
                                    el,
                                    bt,
                                    br,
                                    bb,
                                    blend(blend(card_bg, COL_INK, bar_a), COL_EXP, bf.exp_alpha),
                                );
                            }
                        }
                    }

                    if let Some(lnd_off) = spec.lnd_offset {
                        let lnd_a = bf.lnd_alpha * bar_a;
                        if lnd_a > 0.02 && cur_w > lnd_off {
                            let lndl = lx_px(spec.bar_x + lnd_off.max(live_start));
                            if br > lndl {
                                fill_rect_col(
                                    mem_dc,
                                    lndl,
                                    bt,
                                    br,
                                    bb,
                                    blend(blend(card_bg, COL_EXP, bar_a), COL_LND, bf.lnd_alpha),
                                );
                            }
                        }
                    }
                }
            }

            // Right-hand result mini-bar + percentages
            let ra = bf.res_alpha * card_dim;
            if ra > 0.02 {
                let rx = lx_px(RES_X + bf.res_dx);
                let mb_w = sc(56.0);
                let mb_h = sc(8.0).max(4);
                let mb_t = ry - mb_h / 2;
                let mb_b = ry + mb_h / 2;
                round_rect_fill(mem_dc, rx, mb_t, rx + mb_w, mb_b, sc(2.0), blend(card_bg, COL_INK, ra));
                if spec.mini_exp_frac < 1.0 {
                    let ex_l = rx + ((mb_w as f32) * spec.mini_exp_frac).round() as i32;
                    fill_rect_col(mem_dc, ex_l, mb_t, rx + mb_w, mb_b, blend(card_bg, COL_EXP, ra));
                }
                if spec.mini_lnd_frac < 1.0 {
                    let ld_l = rx + ((mb_w as f32) * spec.mini_lnd_frac).round() as i32;
                    fill_rect_col(mem_dc, ld_l, mb_t, rx + mb_w, mb_b, blend(card_bg, COL_LND, ra));
                }

                SelectObject(mem_dc, font_mono_res.0);
                let exp_col = if spec.res_exp_accent { COL_EXP_TEXT } else { COL_AXIS };
                let lnd_col = if spec.res_lnd_accent { COL_LND } else { COL_AXIS };
                draw_text(
                    mem_dc,
                    spec.res_exp_text,
                    rx + mb_w,
                    ry - sc(9.0),
                    rx + mb_w + sc(58.0),
                    ry + sc(9.0),
                    blend(card_bg, exp_col, ra),
                    (DT_RIGHT | DT_VCENTER | DT_SINGLELINE).0,
                );
                draw_text(
                    mem_dc,
                    spec.res_lnd_text,
                    rx + mb_w + sc(58.0),
                    ry - sc(9.0),
                    rx + mb_w + sc(116.0),
                    ry + sc(9.0),
                    blend(card_bg, lnd_col, ra),
                    (DT_RIGHT | DT_VCENTER | DT_SINGLELINE).0,
                );
            }
        }

        // Expanding threshold pulse rings
        let null_brush = GetStockObject(NULL_BRUSH);
        for pulse in frame.pulses {
            let pa = pulse.alpha * card_dim;
            if pa > 0.03 && pulse.radius > 1.0 {
                let pcx = lx_px(pulse.cx);
                let pcy = ly_px(pulse.cy);
                let pr = sc(pulse.radius).max(2);
                let base_col = if pulse.is_lnd { COL_LND } else { COL_EXP };
                let pen = GdiObj(HGDIOBJ(
                    CreatePen(PS_SOLID, sc(2.0).max(1), blend(card_bg, base_col, pa)).0,
                ));
                let ob = SelectObject(mem_dc, null_brush);
                let op = SelectObject(mem_dc, pen.0);
                let _ = Ellipse(mem_dc, pcx - pr, pcy - pr, pcx + pr, pcy + pr);
                let _ = SelectObject(mem_dc, op);
                let _ = SelectObject(mem_dc, ob);
            }
        }

        // Vertical playhead line + knob
        let pha = frame.playhead_alpha * card_dim;
        if pha > 0.02 {
            let px = lx_px(frame.playhead_x);
            let py = ly_px(frame.knob_y);
            fill_rect_col(
                mem_dc,
                px - sc(1.0).max(1),
                ly_px(10.0),
                px + sc(1.0).max(1),
                ly_px(158.0),
                blend(card_bg, COL_ACCENT, pha * 0.34),
            );
            let kr = sc(7.0).max(4);
            let pen = GdiObj(HGDIOBJ(
                CreatePen(PS_SOLID, sc(3.0).max(2), blend(card_bg, COL_ACCENT, pha)).0,
            ));
            let br = GdiObj(HGDIOBJ(CreateSolidBrush(card_bg).0));
            let ob = SelectObject(mem_dc, br.0);
            let op = SelectObject(mem_dc, pen.0);
            let _ = Ellipse(mem_dc, px - kr, py - kr, px + kr, py + kr);
            let _ = SelectObject(mem_dc, op);
            let _ = SelectObject(mem_dc, ob);
        }

        // 4. Status line or Error panel below the card
        state.buttons = SplashButtons::default();
        if let Some(ref err) = state.error_text {
            let err_w = sc(600.0).min(w - sc(48.0)).max(sc(340.0));
            let err_l = cx - err_w / 2;
            let err_t = card_b + sc(20.0);
            let err_b = err_t + sc(96.0);

            let err_brush = GdiObj(HGDIOBJ(CreateSolidBrush(COL_ERR_BG).0));
            let err_pen = GdiObj(HGDIOBJ(CreatePen(PS_SOLID, 1, COL_ERR_BORDER).0));
            let ob = SelectObject(mem_dc, err_brush.0);
            let op = SelectObject(mem_dc, err_pen.0);
            let _ = RoundRect(mem_dc, err_l, err_t, err_l + err_w, err_b, sc(16.0), sc(16.0));
            let _ = SelectObject(mem_dc, op);
            let _ = SelectObject(mem_dc, ob);

            SelectObject(mem_dc, font_status.0);
            draw_text(
                mem_dc,
                err,
                err_l + sc(16.0),
                err_t + sc(12.0),
                err_l + err_w - sc(16.0),
                err_b - sc(12.0),
                COL_ERR_TEXT,
                (DT_LEFT | DT_WORDBREAK).0,
            );

            let btn_t = err_b + sc(14.0);
            let btn_h = sc(34.0);
            let retry_rc = RECT {
                left: err_l,
                top: btn_t,
                right: err_l + sc(108.0),
                bottom: btn_t + btn_h,
            };
            let log_rc = RECT {
                left: retry_rc.right + sc(10.0),
                top: btn_t,
                right: retry_rc.right + sc(132.0),
                bottom: btn_t + btn_h,
            };
            state.buttons.retry = retry_rc;
            state.buttons.open_log = log_rc;

            SelectObject(mem_dc, font_btn.0);
            round_rect_fill(
                mem_dc,
                retry_rc.left,
                retry_rc.top,
                retry_rc.right,
                retry_rc.bottom,
                sc(8.0),
                if state.hover_retry { COL_BTN_HOVER } else { COL_INK },
            );
            draw_text(
                mem_dc,
                "Retry",
                retry_rc.left,
                retry_rc.top,
                retry_rc.right,
                retry_rc.bottom,
                COL_CARD,
                (DT_CENTER | DT_VCENTER | DT_SINGLELINE).0,
            );

            let log_brush = GdiObj(HGDIOBJ(
                CreateSolidBrush(if state.hover_log { COL_BORDER } else { COL_CARD }).0,
            ));
            let border_pen = GdiObj(HGDIOBJ(CreatePen(PS_SOLID, 1, COL_BORDER).0));
            let ob2 = SelectObject(mem_dc, log_brush.0);
            let op2 = SelectObject(mem_dc, border_pen.0);
            let _ = RoundRect(mem_dc, log_rc.left, log_rc.top, log_rc.right, log_rc.bottom, sc(14.0), sc(14.0));
            let _ = SelectObject(mem_dc, op2);
            let _ = SelectObject(mem_dc, ob2);
            draw_text(
                mem_dc,
                "Open Logs",
                log_rc.left,
                log_rc.top,
                log_rc.right,
                log_rc.bottom,
                COL_INK,
                (DT_CENTER | DT_VCENTER | DT_SINGLELINE).0,
            );
        } else {
            SelectObject(mem_dc, font_status.0);
            let clean = state.status_text.trim_end_matches('.');
            let dots = match frame.dot_count {
                0 => "",
                1 => ".",
                2 => "..",
                _ => "...",
            };
            let status_line = format!("{clean}{dots}");
            draw_text(
                mem_dc,
                &status_line,
                sc(32.0),
                card_b + sc(22.0),
                w - sc(32.0),
                card_b + sc(48.0),
                COL_MUTED,
                (DT_CENTER | DT_VCENTER | DT_SINGLELINE).0,
            );
        }

        let _ = SelectObject(mem_dc, old_font);
        let _ = BitBlt(hdc, 0, 0, w, h, Some(mem_dc), 0, 0, SRCCOPY);
        let _ = SelectObject(mem_dc, old_bmp);
        let _ = DeleteObject(HGDIOBJ(bmp.0));
        let _ = DeleteDC(mem_dc);
    }
}
