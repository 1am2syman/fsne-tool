//! Pure keyframe evaluator for FSNE's signature Selling Queue boot animation.
//!
//! Mirrors the exact 3-second choreography and geometry of `ui/boot_animation.html`
//! so `FSNE.exe` plays the native VSync-paced Selling Queue animation synchronously
//! from Frame 1 with zero browser cold-start latency.

#![cfg_attr(not(windows), allow(dead_code))]

pub const CYCLE_SECS: f32 = 3.0;
/// Small initial phase offset (1.2% of 3.0s = 36 ms) so Frame 1 already shows Batch 1
/// growing out of Today and every subsequent frame advances visibly.
pub const START_OFFSET_SECS: f32 = 0.036;

pub const PLOT_W: f32 = 912.0;
pub const PLOT_H: f32 = 184.0;
pub const LANE_X: f32 = 66.0;
pub const SEP_X: f32 = 658.0;
pub const RES_X: f32 = 674.0;
pub const AXIS_Y: f32 = 162.0;

/// Compute the uniform scale factor (logical CSS px -> physical client px) so the
/// Selling Queue card matches `ui/boot_animation.html` responsive zoom while always
/// fitting inside the window with comfortable margins.
pub fn compute_layout_scale(w: f32, h: f32, dpi_scale: f32, is_error: bool) -> f32 {
    let dpi = dpi_scale.max(0.5);
    let logical_w = w / dpi;
    let logical_h = h / dpi;
    let base_zoom = if logical_w >= 1700.0 && logical_h >= 900.0 {
        1.45
    } else if logical_w >= 1300.0 && logical_h >= 740.0 {
        1.25
    } else {
        1.0
    };
    let fit_w = (w - 48.0 * dpi).max(400.0) / 964.0;
    let content_h = if is_error { 560.0 } else { 440.0 };
    let fit_h = (h - 80.0 * dpi).max(320.0) / content_h;
    (base_zoom * dpi).min(fit_w).min(fit_h).max(0.55)
}

#[derive(Debug, Clone, Copy)]
pub struct BatchSpec {
    pub label: &'static str,
    pub y: f32,
    pub track_w: f32,
    pub bar_x: f32,
    pub bar_w: f32,
    pub tick_300: Option<f32>,
    pub tick_90: Option<f32>,
    pub tick_exp: Option<f32>,
    pub exp_offset: Option<f32>,
    pub lnd_offset: Option<f32>,
    pub grow_start: f32,
    pub grow_end: f32,
    pub drain_start: f32,
    pub drain_end: f32,
    pub drain_w: f32,
    pub exp_in_start: f32,
    pub exp_in_end: f32,
    pub lnd_in_start: f32,
    pub lnd_in_end: f32,
    pub res_in_start: f32,
    pub res_in_end: f32,
    pub res_exp_text: &'static str,
    pub res_lnd_text: &'static str,
    pub res_exp_accent: bool,
    pub res_lnd_accent: bool,
    pub mini_exp_frac: f32,
    pub mini_lnd_frac: f32,
}

pub const BATCHES: [BatchSpec; 4] = [
    BatchSpec {
        label: "Batch 1",
        y: 34.0,
        track_w: 400.0,
        bar_x: 0.0,
        bar_w: 150.0,
        tick_300: Some(219.0),
        tick_90: Some(345.0),
        tick_exp: Some(399.0),
        exp_offset: None,
        lnd_offset: None,
        grow_start: 0.52,
        grow_end: 6.25,
        drain_start: 9.38,
        drain_end: 23.49,
        drain_w: 150.0,
        exp_in_start: 100.0,
        exp_in_end: 100.0,
        lnd_in_start: 100.0,
        lnd_in_end: 100.0,
        res_in_start: 24.01,
        res_in_end: 27.13,
        res_exp_text: "0%",
        res_lnd_text: "0%",
        res_exp_accent: false,
        res_lnd_accent: false,
        mini_exp_frac: 1.0,
        mini_lnd_frac: 1.0,
    },
    BatchSpec {
        label: "Batch 2",
        y: 68.0,
        track_w: 455.0,
        bar_x: 150.0,
        bar_w: 180.0,
        tick_300: Some(274.0),
        tick_90: Some(400.0),
        tick_exp: Some(454.0),
        exp_offset: Some(125.0),
        lnd_offset: None,
        grow_start: 1.46,
        grow_end: 7.19,
        drain_start: 23.49,
        drain_end: 40.42,
        drain_w: 180.0,
        exp_in_start: 35.04,
        exp_in_end: 36.71,
        lnd_in_start: 100.0,
        lnd_in_end: 100.0,
        res_in_start: 40.94,
        res_in_end: 44.07,
        res_exp_text: "31%",
        res_lnd_text: "0%",
        res_exp_accent: true,
        res_lnd_accent: false,
        mini_exp_frac: 0.69,
        mini_lnd_frac: 1.0,
    },
    BatchSpec {
        label: "Batch 3",
        y: 102.0,
        track_w: 540.0,
        bar_x: 330.0,
        bar_w: 206.0,
        tick_300: Some(359.0),
        tick_90: Some(485.0),
        tick_exp: Some(539.0),
        exp_offset: Some(30.0),
        lnd_offset: Some(156.0),
        grow_start: 2.40,
        grow_end: 8.12,
        drain_start: 40.42,
        drain_end: 55.10,
        drain_w: 156.0,
        exp_in_start: 43.04,
        exp_in_end: 44.70,
        lnd_in_start: 54.89,
        lnd_in_end: 56.56,
        res_in_start: 55.62,
        res_in_end: 58.75,
        res_exp_text: "85%",
        res_lnd_text: "24%",
        res_exp_accent: true,
        res_lnd_accent: true,
        mini_exp_frac: 0.15,
        mini_lnd_frac: 0.76,
    },
    BatchSpec {
        label: "Batch 4",
        y: 136.0,
        track_w: 640.0,
        bar_x: 486.0,
        bar_w: 134.0,
        tick_300: None,
        tick_90: None,
        tick_exp: None,
        exp_offset: None,
        lnd_offset: None,
        grow_start: 3.33,
        grow_end: 9.06,
        drain_start: 55.10,
        drain_end: 67.71,
        drain_w: 134.0,
        exp_in_start: 100.0,
        exp_in_end: 100.0,
        lnd_in_start: 100.0,
        lnd_in_end: 100.0,
        res_in_start: 68.23,
        res_in_end: 71.35,
        res_exp_text: "0%",
        res_lnd_text: "0%",
        res_exp_accent: false,
        res_lnd_accent: false,
        mini_exp_frac: 1.0,
        mini_lnd_frac: 1.0,
    },
];

pub const AXIS_TICKS: [(&str, f32); 6] = [
    ("Today", 0.0),
    ("6M", 109.5),
    ("12M", 219.0),
    ("18M", 328.5),
    ("24M", 438.0),
    ("30M", 547.5),
];

#[derive(Debug, Clone, Copy)]
pub struct BatchFrame {
    pub scale_x: f32,
    pub bar_alpha: f32,
    pub drain_px: f32,
    pub exp_alpha: f32,
    pub lnd_alpha: f32,
    pub res_alpha: f32,
    pub res_dx: f32,
}

#[derive(Debug, Clone, Copy)]
pub struct PulseFrame {
    pub cx: f32,
    pub cy: f32,
    pub radius: f32,
    pub alpha: f32,
    pub is_lnd: bool,
}

#[derive(Debug, Clone, Copy)]
pub struct QueueFrame {
    #[cfg_attr(not(test), allow(dead_code))]
    pub phase_pct: f32,
    pub batches: [BatchFrame; 4],
    pub playhead_x: f32,
    pub playhead_alpha: f32,
    pub knob_y: f32,
    pub legend_exp_alpha: f32,
    pub legend_lnd_alpha: f32,
    pub pulses: [PulseFrame; 3],
    pub dot_alphas: [f32; 3],
}

fn ramp(p: f32, a: f32, b: f32) -> f32 {
    if b <= a {
        return if p >= b { 1.0 } else { 0.0 };
    }
    ((p - a) / (b - a)).clamp(0.0, 1.0)
}

fn ease_out_cubic(u: f32) -> f32 {
    let inv = 1.0 - u.clamp(0.0, 1.0);
    1.0 - inv * inv * inv
}

fn eval_pulse(p: f32, start: f32, peak: f32, end: f32, cx: f32, cy: f32, is_lnd: bool) -> PulseFrame {
    if p <= start || p >= end {
        return PulseFrame {
            cx,
            cy,
            radius: 0.0,
            alpha: 0.0,
            is_lnd,
        };
    }
    if p < peak {
        let u = ramp(p, start, peak);
        let scale = 0.3 + 0.1 * u;
        PulseFrame {
            cx,
            cy,
            radius: 9.0 * scale,
            alpha: u,
            is_lnd,
        }
    } else {
        let u = ease_out_cubic(ramp(p, peak, end));
        let scale = 0.4 + 1.7 * u;
        PulseFrame {
            cx,
            cy,
            radius: 9.0 * scale,
            alpha: 1.0 - u,
            is_lnd,
        }
    }
}

pub fn evaluate_queue_frame(elapsed_secs: f32) -> QueueFrame {
    let t = (elapsed_secs.max(0.0) + START_OFFSET_SECS) % CYCLE_SECS;
    let p = (t / CYCLE_SECS) * 100.0;

    let global_fade = 1.0 - ramp(p, 89.58, 96.88);

    let mut batches = [BatchFrame {
        scale_x: 0.0,
        bar_alpha: 0.0,
        drain_px: 0.0,
        exp_alpha: 0.0,
        lnd_alpha: 0.0,
        res_alpha: 0.0,
        res_dx: -6.0,
    }; 4];

    for (i, spec) in BATCHES.iter().enumerate() {
        let scale_x = ease_out_cubic(ramp(p, spec.grow_start, spec.grow_end));
        let drain_px = ramp(p, spec.drain_start, spec.drain_end) * spec.drain_w;
        let exp_alpha = if spec.exp_offset.is_some() {
            ramp(p, spec.exp_in_start, spec.exp_in_end)
        } else {
            0.0
        };
        let lnd_alpha = if spec.lnd_offset.is_some() {
            ramp(p, spec.lnd_in_start, spec.lnd_in_end)
        } else {
            0.0
        };
        let res_in = ramp(p, spec.res_in_start, spec.res_in_end);
        batches[i] = BatchFrame {
            scale_x,
            bar_alpha: global_fade,
            drain_px,
            exp_alpha,
            lnd_alpha,
            res_alpha: res_in * global_fade,
            res_dx: -6.0 * (1.0 - res_in),
        };
    }

    let playhead_x = ramp(p, 9.38, 67.71) * 620.0;
    let playhead_alpha = ramp(p, 5.21, 8.85) * (1.0 - ramp(p, 89.58, 93.75));

    let knob_y = if p < 22.86 {
        34.0
    } else if p < 24.53 {
        34.0 + 34.0 * ramp(p, 22.86, 24.53)
    } else if p < 39.80 {
        68.0
    } else if p < 41.47 {
        68.0 + 34.0 * ramp(p, 39.80, 41.47)
    } else if p < 54.48 {
        102.0
    } else if p < 56.14 {
        102.0 + 34.0 * ramp(p, 54.48, 56.14)
    } else {
        136.0
    };

    let legend_exp_alpha =
        0.32 + 0.68 * ramp(p, 35.25, 37.33) * (1.0 - ramp(p, 89.58, 96.88));
    let legend_lnd_alpha =
        0.32 + 0.68 * ramp(p, 55.10, 57.18) * (1.0 - ramp(p, 89.58, 96.88));

    let pulses = [
        eval_pulse(p, 35.25, 35.67, 43.06, 275.0, 68.0, false),
        eval_pulse(p, 43.25, 43.66, 51.06, 360.0, 102.0, false),
        eval_pulse(p, 55.10, 55.52, 62.91, 486.0, 102.0, true),
    ];

    // Mirrors `#fsne-boot .fb-msg i { animation: fb-blink 1.4s steps(1) infinite }`
    // with 0.0s / 0.2s / 0.4s staggered delays so the centered status line never shifts.
    let dot_alpha = |delay: f32| -> f32 {
        let local = elapsed_secs.max(0.0) - delay;
        if local < 0.0 {
            return 0.25;
        }
        let phase = (local % 1.4) / 1.4;
        if phase >= 0.5 { 1.0 } else { 0.25 }
    };
    let dot_alphas = [dot_alpha(0.0), dot_alpha(0.2), dot_alpha(0.4)];

    QueueFrame {
        phase_pct: p,
        batches,
        playhead_x,
        playhead_alpha,
        knob_y,
        legend_exp_alpha,
        legend_lnd_alpha,
        pulses,
        dot_alphas,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frame_one_is_already_animating_and_advances_every_tick() {
        let f0 = evaluate_queue_frame(0.0);
        let f1 = evaluate_queue_frame(0.016);
        let f2 = evaluate_queue_frame(0.032);
        assert!(
            f0.batches[0].scale_x > 0.1,
            "Batch 1 must already be visibly growing on Frame 1 (got {})",
            f0.batches[0].scale_x
        );
        assert!(
            f1.batches[0].scale_x > f0.batches[0].scale_x,
            "Batch 1 must advance on the very next 16ms frame"
        );
        assert!(
            f2.batches[0].scale_x > f1.batches[0].scale_x,
            "Batch 1 must keep advancing smoothly"
        );
    }

    #[test]
    fn playhead_sweeps_batches_and_triggers_exposure_and_lnd() {
        let before = evaluate_queue_frame(0.25);
        assert_eq!(before.knob_y, 34.0);
        assert_eq!(before.batches[1].exp_alpha, 0.0);

        let mid = evaluate_queue_frame(1.25);
        assert!(mid.playhead_alpha > 0.9);
        assert!(mid.playhead_x > 250.0);
        assert_eq!(mid.knob_y, 102.0);
        assert!(mid.batches[1].exp_alpha > 0.9);
        assert!(mid.batches[0].res_alpha > 0.9);

        let late = evaluate_queue_frame(1.85);
        assert!(late.batches[2].lnd_alpha > 0.9);
        assert!(late.legend_exp_alpha > 0.9);
        assert!(late.legend_lnd_alpha > 0.9);
        assert_eq!(late.knob_y, 136.0);
    }

    #[test]
    fn animation_stays_bounded_across_multiple_cycles() {
        for i in 0..600 {
            let f = evaluate_queue_frame(i as f32 * 0.016);
            assert!((0.0..=100.0).contains(&f.phase_pct));
            assert!((0.0..=620.0).contains(&f.playhead_x));
            assert!((0.0..=1.0).contains(&f.playhead_alpha));
            assert!((34.0..=136.0).contains(&f.knob_y));
            for a in f.dot_alphas {
                assert!((0.25..=1.0).contains(&a));
            }
            for b in f.batches {
                assert!((0.0..=1.0).contains(&b.scale_x));
                assert!((0.0..=1.0).contains(&b.bar_alpha));
                assert!((0.0..=1.0).contains(&b.res_alpha));
            }
        }
    }

    #[test]
    fn playhead_advances_smoothly_at_120hz_without_quantization_stalls() {
        let dt = 1.0 / 120.0;
        let mut prev = evaluate_queue_frame(0.50).playhead_x;
        for step in 1..=120 {
            let cur = evaluate_queue_frame(0.50 + step as f32 * dt).playhead_x;
            assert!(
                cur > prev,
                "Playhead must advance every 120Hz frame (step {step}: {cur} <= {prev})"
            );
            prev = cur;
        }
    }

    #[test]
    fn layout_scale_fits_widescreen_laptop_and_high_dpi_viewports() {
        let fhd_100 = compute_layout_scale(1920.0, 1080.0, 1.0, false);
        assert!(fhd_100 > 1.3 && fhd_100 * 964.0 <= 1920.0);

        let fhd_150 = compute_layout_scale(1920.0, 1080.0, 1.5, false);
        assert!(fhd_150 > 1.4 && fhd_150 * 964.0 <= 1920.0);

        let laptop_768 = compute_layout_scale(1366.0, 768.0, 1.0, false);
        assert!(laptop_768 >= 1.2 && laptop_768 * 964.0 <= 1366.0);

        let error_fit = compute_layout_scale(1366.0, 768.0, 1.0, true);
        assert!(error_fit * 560.0 <= 768.0);
    }
}
