//! The edge of the screen while the agent acts: four thin plain windows, one per side, instead of a see-through
//! layer over the whole screen. A whole-screen layer is composited on every frame and slows the local model that
//! watches the screen; four solid strips cost almost nothing. The full-screen ink stays for guide marks only.

use serde::Deserialize;

/// How thick each strip is, in logical pixels.
pub const RING_PX: f64 = 6.0;

/// The four strips, in the order their windows are made.
pub const SIDES: [&str; 4] = ["ring-top", "ring-bottom", "ring-left", "ring-right"];

/// What the edge shows. Decided by the overlay (src/core/ring.ts).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Ring {
    /// The agent acts.
    Blue,
    /// A dry run: nothing is clicked, so a paler edge.
    Dry,
    /// Your move: paused, asking, or just undone.
    Amber,
    #[default]
    None,
}

impl Ring {
    /// The strips' colour, as red, green, blue and alpha; none hides them.
    pub fn color(self) -> Option<(u8, u8, u8, u8)> {
        match self {
            Ring::Blue => Some((80, 170, 255, 255)),
            Ring::Dry => Some((170, 210, 255, 255)),
            Ring::Amber => Some((255, 176, 50, 255)),
            Ring::None => None,
        }
    }
}

/// A rectangle in physical pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
}

/// The four strips along a screen at `(x, y)` of `w` by `h` physical pixels, in the order of `SIDES`.
/// The top and bottom strips run the full width and cover the corners; the sides fill the height between them.
pub fn strips(x: i32, y: i32, w: u32, h: u32, scale: f64) -> [Rect; 4] {
    let t = ((RING_PX * scale).round() as u32).clamp(1, w.min(h) / 2);
    let between = h - 2 * t;
    [
        Rect { x, y, w, h: t },
        Rect { x, y: y + (h - t) as i32, w, h: t },
        Rect { x, y: y + t as i32, w: t, h: between },
        Rect { x: x + (w - t) as i32, y: y + t as i32, w: t, h: between },
    ]
}

/// What the overlay asks to have on screen.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Default)]
pub struct Marks {
    pub ring: Ring,
    /// Whether the full-screen ink is needed, for a guide mark.
    pub ink: bool,
}

/// What the windows must do to go from one set of marks to the next. Only what changed is touched.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Change {
    pub ring: Option<Ring>,
    pub ink: Option<bool>,
}

pub fn change(prev: Marks, next: Marks) -> Change {
    Change {
        ring: (prev.ring != next.ring).then_some(next.ring),
        ink: (prev.ink != next.ink).then_some(next.ink),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_frame_the_screen_without_overlap() {
        let [top, bottom, left, right] = strips(0, 0, 1440, 900, 1.0);
        assert_eq!(top, Rect { x: 0, y: 0, w: 1440, h: 6 });
        assert_eq!(bottom, Rect { x: 0, y: 894, w: 1440, h: 6 });
        assert_eq!(left, Rect { x: 0, y: 6, w: 6, h: 888 });
        assert_eq!(right, Rect { x: 1434, y: 6, w: 6, h: 888 });
    }

    #[test]
    fn strips_keep_their_logical_thickness_on_a_retina_screen() {
        let [top, _, _, right] = strips(0, 0, 2880, 1800, 2.0);
        assert_eq!(top.h, 12);
        assert_eq!(right, Rect { x: 2868, y: 12, w: 12, h: 1776 });
    }

    #[test]
    fn strips_follow_a_screen_left_of_and_above_the_main_one() {
        let [top, bottom, left, right] = strips(-1920, -200, 1920, 1080, 1.0);
        assert_eq!(top, Rect { x: -1920, y: -200, w: 1920, h: 6 });
        assert_eq!(bottom.y, -200 + 1074);
        assert_eq!(left.x, -1920);
        assert_eq!(right.x, -1920 + 1914);
    }

    #[test]
    fn strips_never_outgrow_a_tiny_screen() {
        let [top, _, left, _] = strips(0, 0, 8, 8, 2.0);
        assert_eq!(top.h, 4);
        assert_eq!(left.h, 0);
    }

    #[test]
    fn each_ring_has_its_colour_and_none_hides() {
        assert_eq!(Ring::Blue.color(), Some((80, 170, 255, 255)));
        assert_ne!(Ring::Dry.color(), Ring::Blue.color());
        assert_eq!(Ring::Amber.color(), Some((255, 176, 50, 255)));
        assert_eq!(Ring::None.color(), None);
    }

    #[test]
    fn only_what_changed_is_touched() {
        let idle = Marks::default();
        let acting = Marks { ring: Ring::Blue, ink: false };
        assert_eq!(change(idle, idle), Change::default());
        assert_eq!(change(idle, acting), Change { ring: Some(Ring::Blue), ink: None });
        let guiding = Marks { ring: Ring::None, ink: true };
        assert_eq!(change(acting, guiding), Change { ring: Some(Ring::None), ink: Some(true) });
    }

    #[test]
    fn marks_read_from_the_overlay() {
        let marks: Marks = serde_json::from_str(r#"{"ring":"amber","ink":false}"#).unwrap();
        assert_eq!(marks, Marks { ring: Ring::Amber, ink: false });
    }
}
