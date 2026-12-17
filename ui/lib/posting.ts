// "Timer on" is fine only while something can post: with the planner off and nothing waiting, running or booked, the timer has nothing to run.
export function timerLabel(s: { timer: { installed: boolean }; posting?: { can_post: boolean } }) {
  if (!s.timer.installed) return "Timer off";
  return s.posting?.can_post === false ? "Timer on, nothing can post" : "Timer on";
}
