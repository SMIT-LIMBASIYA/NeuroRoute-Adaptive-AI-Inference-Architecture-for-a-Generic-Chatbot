// The question box: grows with its text, Enter sends (Shift+Enter adds a line), and three lights
// travel around its outline. The lights move slowly while idle, faster while you type, and
// fastest while an answer is being worked on. With reduced motion they stay still.
const NS = "http://www.w3.org/2000/svg";
const LAP_MS = 16000; // one lap at idle speed
const DOT = 10; // px of outline each light covers
const RATES = { idle: 1, focus: 1.9, busy: 5 };
const MAX_CHARS = 2000;

export function initComposer({ form, input, counter }) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "led-ring");
  svg.setAttribute("aria-hidden", "true");
  const lights = ["l1", "l2", "l3"].map((cls) => {
    const halo = document.createElementNS(NS, "rect");
    const led = document.createElementNS(NS, "rect");
    halo.setAttribute("class", `halo ${cls}`);
    led.setAttribute("class", `led ${cls}`);
    svg.append(halo, led);
    return [halo, led];
  });
  form.prepend(svg);

  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let animations = [];
  let state = "idle";
  let lastSize = "";

  function layout() {
    const w = form.offsetWidth + 2;
    const h = form.offsetHeight + 2;
    if (!w || !h || w < 10) return; // hidden tab
    const size = `${w}x${h}`;
    if (size === lastSize) return;
    lastSize = size;
    // Centre the lights on the 1px border: the svg starts 1px outside the form.
    const W = w - 3, H = h - 3;
    const radius = Math.min(parseFloat(getComputedStyle(form).borderTopLeftRadius) || 22, W / 2, H / 2);
    const perimeter = 2 * (W + H) - 8 * radius + 2 * Math.PI * radius;
    const progress = animations[0] && animations[0].currentTime !== null
      ? (animations[0].currentTime % LAP_MS) : 0;
    animations.forEach((a) => a.cancel());
    animations = [];
    lights.forEach((pair, i) => {
      const start = -(i * perimeter) / 3;
      pair.forEach((r) => {
        r.setAttribute("x", "1.5");
        r.setAttribute("y", "1.5");
        r.setAttribute("width", String(W));
        r.setAttribute("height", String(H));
        r.setAttribute("rx", String(radius));
        r.style.strokeDasharray = `${DOT} ${perimeter - DOT}`;
        r.style.strokeDashoffset = `${start}px`;
        if (reduced.matches || !r.animate) return;
        const anim = r.animate(
          [{ strokeDashoffset: `${start}px` }, { strokeDashoffset: `${start - perimeter}px` }],
          { duration: LAP_MS, iterations: Infinity });
        anim.currentTime = progress;
        anim.playbackRate = RATES[state];
        animations.push(anim);
      });
    });
  }

  function setState(next) {
    state = next;
    for (const a of animations) {
      if (a.updatePlaybackRate) a.updatePlaybackRate(RATES[state]);
      else a.playbackRate = RATES[state];
    }
  }
  const restState = () => (form.classList.contains("busy") ? "busy" : form.contains(document.activeElement) ? "focus" : "idle");

  if (window.ResizeObserver) new ResizeObserver(layout).observe(form);
  reduced.addEventListener?.("change", () => { lastSize = ""; layout(); });
  form.addEventListener("focusin", () => setState(restState()));
  form.addEventListener("focusout", () => setTimeout(() => setState(restState()), 0));

  function autosize() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
    const n = input.value.length;
    counter.textContent = n > MAX_CHARS * 0.75 ? `${n} / ${MAX_CHARS}` : "";
    counter.classList.toggle("near", n > MAX_CHARS * 0.9);
  }
  // Phones get a placeholder that fits on one line, and a "send" key on the keyboard.
  const longHint = input.placeholder;
  const phone = window.matchMedia("(max-width: 760px)");
  const fitHint = () => { input.placeholder = phone.matches ? "Ask a question" : longHint; };
  phone.addEventListener?.("change", fitHint);
  fitHint();
  input.setAttribute("enterkeyhint", "send");

  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });
  layout();

  return {
    setBusy(busy) {
      form.classList.toggle("busy", busy);
      setState(restState());
    },
    clear() { input.value = ""; autosize(); },
    autosize,
  };
}
