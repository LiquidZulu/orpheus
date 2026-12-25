//! That effects do what they say. (That pieces of a track fit together, and that
//! nothing changed by being made faster, has to be checked from Python.)

use std::f64::consts::TAU;

use super::*;

fn sine(hz: f64, size: f64, seconds: f64) -> Sound {
    let ch: Vec<f32> =
        (0..(seconds * SR as f64) as usize).map(|i| ((TAU * hz * i as f64 / SR as f64).sin() * size) as f32).collect();
    Sound { ch: [ch.clone(), ch], from: 0 }
}

fn apply(x: &mut Sound, fx: &str) {
    Effect::parse(fx).unwrap().apply(x, None).unwrap();
}

/// The level over the second half, in dB of a sine's peak.
fn level(x: &Sound) -> f64 {
    let half = &x.ch[0][x.len() / 2..];
    10.0 * (half.iter().map(|s| (*s as f64).powi(2)).sum::<f64>() / half.len() as f64 * 2.0).log10()
}

fn response(fx: &str, hz: f64) -> f64 {
    let mut x = sine(hz, 1.0, 1.5);
    apply(&mut x, fx);
    // away from the end, where a filter that looks ahead has nothing to see
    x.ch.iter_mut().for_each(|ch| ch.truncate(SR));
    level(&x)
}

#[track_caller]
fn near(got: f64, want: f64, by: f64) {
    assert!((got - want).abs() <= by, "got {got:.2}, want {want:.2}");
}

#[test]
fn filters_have_their_corners_and_slopes() {
    for (rolloff, order) in [(6, 1.0), (12, 2.0), (24, 4.0), (36, 6.0), (48, 8.0)] {
        near(response(&format!("low_pass;hz=1000;rolloff={rolloff}"), 1000.0), -3.0, 0.1);
        near(response(&format!("high_pass;hz=1000;rolloff={rolloff}"), 1000.0), -3.0, 0.1);
        near(response(&format!("high_pass;hz=1000;rolloff={rolloff}"), 500.0), -10.0 * (1.0 + 4f64.powf(order)).log10(), 0.3);
    }
    assert!(response("notch;hz=1000;q=2", 1000.0) < -60.0);
    near(response("notch;hz=1000;q=2", 4000.0), 0.0, 0.2);
    for (side, there, elsewhere) in [("low", 60.0, 5000.0), ("high", 8000.0, 100.0)] {
        near(response(&format!("shelf;side={side};hz=700;gain_db=9"), there), 9.0, 0.3);
        near(response(&format!("shelf;side={side};hz=700;gain_db=9"), elsewhere), 0.0, 0.3);
    }
}

#[test]
fn classic_filters_are_classic() {
    for side in ["low", "high"] {
        // an octave into the band and out of it
        let (inside, outside) = if side == "low" { (500.0, 2000.0) } else { (2000.0, 500.0) };
        for order in 1..=10 {
            let fx = |family| format!("classic_filter;family={family};side={side};hz=1000;order={order};ripple_db=1;stop_db=40");
            near(response(&fx("butterworth"), 1000.0), -3.0, 0.1);
            near(response(&fx("chebyshev 1"), 1000.0), -1.0, 0.15);
            near(response(&fx("chebyshev 1"), inside), -0.5, 0.6);
            near(response(&fx("chebyshev 2"), 1000.0), -40.0, 0.3);
            near(response(&fx("chebyshev 2"), inside), 0.0, if order > 4 { 1.2 } else { 40.0 });
            assert!(response(&fx("chebyshev 2"), outside) < -39.5, "{side} {order}");
            let steep = response(&fx("butterworth"), outside);
            near(steep, -10.0 * (1.0 + 4f64.powi(order)).log10(), 0.9 * order as f64);
        }
    }
}

#[test]
fn equalizers_follow_their_curves() {
    let bands: String = filters::GRAPHIC.iter().map(|hz| format!(";hz_{hz}={}", if *hz == 1000.0 { 12 } else { 0 })).collect();
    let fx = format!("graphic_eq{bands}");
    near(response(&fx, 1000.0), 12.0, 0.2);
    near(response(&fx, 500.0), 0.0, 0.2);
    near(response(&fx, 4000.0), 0.0, 0.2);
    let points: String = (1..=8).map(|i| format!(";hz_{i}={};db_{i}={}", 50 << i, -3 * i)).collect();
    let fx = format!("filter_curve{points}");
    near(response(&fx, 400.0), -9.0, 0.3);
    near(response(&fx, 565.7), -10.5, 0.3);
    // and the same when they move, here without going anywhere
    let moving = fx.replace("db_3=-9", "db_3=@0/-9/9000000/-9");
    near(response(&moving, 400.0), -9.0, 0.3);
}

#[test]
fn compressor_has_its_ratio() {
    let fx = "compressor;threshold=0;ratio=4;makeup_db=0;knee=0;attack_ms=1;release_ms=300;lookahead_ms=2";
    let out = |db: f64| {
        let mut x = sine(1000.0, from_db(db), 1.0);
        apply(&mut x, fx);
        level(&x)
    };
    near(out(16.0) - out(8.0), 2.0, 0.3);
    near(out(-8.0) - out(-16.0), 8.0, 0.1);
}

#[test]
fn nothing_gets_past_the_limiter() {
    for (gain, look) in [(0, 1.0), (12, 5.0), (30, 0.5), (24, 50.0)] {
        let mut x = sine(90.0, 1.0, 1.0);
        for i in (0..x.len()).step_by(3777) {
            x.ch[i % 2][i] = 5.0;
        }
        apply(&mut x, &format!("limiter;gain_db={gain};ceiling=0;knee=2;release_ms=20;lookahead_ms={look}"));
        let peak = x.ch.iter().flatten().fold(0f32, |m, s| m.max(s.abs()));
        assert!(peak <= 1.002, "{gain} {look}: {peak}");
    }
}

#[test]
fn echoes_come_when_they_should() {
    let click = || {
        let mut x = Sound { ch: [vec![0.0; SR], vec![0.0; SR]], from: 0 };
        x.ch[0][100] = 1.0;
        x
    };
    let mut x = click();
    apply(&mut x, "echo;time=0.1;decay=0.5");
    let at = |x: &Sound, k: usize| x.ch[0][100 + k * SR / 10] as f64;
    near(at(&x, 1), 0.5, 1e-3);
    near(at(&x, 3), 0.125, 1e-3);
    let mut x = click();
    apply(&mut x, "delay;time=0.1;echoes=2;level_db=-6.0206;kind=regular;semitones=0");
    near(at(&x, 2), 0.25, 1e-3);
    near(at(&x, 3), 0.0, 1e-6);
}

#[test]
fn distortion_is_as_loud_as_before() {
    for kind in ["soft clip", "hard clip", "soft overdrive", "medium overdrive", "hard overdrive", "cubic",
                 "even harmonics", "expand and compress", "leveller", "rectifier", "hard limiter"] {
        for amount in [0.0, 0.3, 0.7, 1.0] {
            let mut x = sine(200.0, 2f64.sqrt(), 1.0); // RMS 1
            apply(&mut x, &format!("distortion;kind={kind};amount={amount};tone_hz=20000;output_db=0;mix=1"));
            near(level(&x), 3.0, 4.5);
        }
    }
}

#[test]
fn a_centre_is_found() {
    let mix = |action: &str| {
        let (mut both, left) = (sine(1000.0, 1.0, 1.0), sine(3000.0, 1.0, 1.0));
        both.ch[0].iter_mut().zip(&left.ch[0]).for_each(|(b, l)| *b += l);
        apply(&mut both, &format!("center;action={action};strength=1;low_hz=20;high_hz=20000"));
        both
    };
    // the one in the middle is all that the right has
    let part = SR / 2..SR * 3 / 4;
    near(10.0 * mix("isolate").ch[1][part.clone()].iter().map(|s| s * s).sum::<f32>().log10() as f64,
         10.0 * (SR as f64 / 8.0).log10(), 0.3);
    assert!(mix("remove").ch[1][part].iter().all(|s| s.abs() < 0.03));
}

#[test]
fn slices_are_put_in_order() {
    let count = || {
        let ch: Vec<f32> = (0..40_000).map(|i| i as f32).collect();
        Sound { ch: [ch.clone(), ch], from: 0 }
    };
    let mut x = count();
    apply(&mut x, "reverse;cuts=c/0/10000/20000/30000/40000;mix=1");
    assert_eq!((x.ch[0][15_000], x.ch[0][29_000]), (14_999.0, 20_999.0));
    let mut x = count();
    apply(&mut x, "repeat;cuts=c/0/5000/10000/15000/20000/25000/30000/35000/40000;times=4;mix=1");
    assert_eq!((x.ch[0][3000], x.ch[0][13_000], x.ch[0][38_000]), (3000.0, 3000.0, 23_000.0));
    let mut x = count();
    apply(&mut x, "tape_speed;cuts=c/0/20000/40000;speed=0.5;mix=1");
    assert_eq!((x.ch[0][10_000], x.ch[0][30_000]), (5000.0, 25_000.0));
}
