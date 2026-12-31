// The help chat: a small window at the bottom right of every page that answers questions about
// the product (POST /help, finsight.help). A phone has no free corner: there its button stands in
// the header, and the window fills the screen. It keeps its own conversation, in this tab only, and
// touches the main chat in one case: a question about a company can be handed over to it.
(() => {
  "use strict";
  const { name, product, outside } = document.currentScript.dataset;
  const STORE = "finsight.help";
  const HANDED_OVER = "finsight.ask"; // read by the chat page
  const KEEP = 30; // messages
  const STARTERS = [
    "What can I ask here?",
    "What does “SEC verified” mean?",
    "Why was my question declined?",
    "How was it built?",
  ];
  const phone = matchMedia("(max-width:600px)"); // the same width as in site.css
  let state = { open: false, items: [] };
  try { state = JSON.parse(sessionStorage.getItem(STORE)) || state; } catch (e) {} // can be blocked

  function save() {
    state.items = state.items.slice(-KEEP);
    try { sessionStorage.setItem(STORE, JSON.stringify(state)); } catch (e) {}
  }
  // All text from the server is inserted as text, never as HTML.
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function button(cls, text, onClick) {
    const b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  const opener = button("help-open", "", () => show(true));
  function bird() { // one for light and one for dark pages; site.css shows one of them
    return ["bird", "bird-dark"].map((file) => {
      const picture = el("img", file === "bird" ? "light" : "dark");
      picture.src = `/brand/${file}.svg`;
      picture.alt = "";
      return picture;
    });
  }
  opener.append(...bird(), el("span", "", name));
  opener.setAttribute("aria-label", `${name}: help about ${product}`);
  opener.title = `Ask ${name} about ${product}`;

  const box = el("section", "help-box");
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", `${name}, the help chat`);
  box.tabIndex = -1; // see enter()
  const top = el("div", "help-top");
  const heading = el("div");
  heading.append(el("b", "", name), el("span", "", `Help about ${product}`));
  const clear = button("help-link", "Clear", () => {
    state.items = [];
    save();
    draw();
    enter();
  });
  const close = button("help-close", "×", () => show(false));
  close.setAttribute("aria-label", "Close the help chat");
  top.append(...bird(), heading, clear, close);
  const log = el("div", "help-log");
  log.setAttribute("aria-live", "polite");
  log.tabIndex = 0; // it scrolls, so the keyboard must reach it
  const form = el("form", "help-form");
  const input = el("input");
  input.maxLength = 500;
  input.autocomplete = "off";
  input.placeholder = `Ask about ${product}`;
  input.setAttribute("aria-label", `Your question to ${name}`);
  const send = el("button", "", "Send");
  form.append(input, send);
  const note = el("p", "help-note", outside
    ? "Your question is sent to an outside AI service and may be kept. Please leave out private information."
    : "Your question may be kept to improve the help. Please leave out private information.");
  box.append(top, log, form, note);

  function show(open) {
    state.open = open;
    save();
    box.hidden = !open;
    opener.hidden = open;
    if (open) { newest(); enter(); } else { stepAside(); opener.focus(); }
  }
  // On a phone the field would bring up the keyboard, which hides half of what there is to read.
  function enter() { (phone.matches ? box : input).focus(); }
  function place() {
    const theme = phone.matches && document.querySelector(".top #theme");
    if (theme) theme.before(opener);
    else document.body.append(opener); // last, so the page's own controls come first
    document.body.append(box);
    box.setAttribute("aria-modal", phone.matches);
    look();
  }
  // The part of the screen that the keyboard leaves free: an iPhone does not resize the page.
  function fit() {
    box.style.setProperty("--free-top", `${visualViewport.offsetTop}px`);
    box.style.setProperty("--free-height", `${visualViewport.height}px`);
  }
  function newest() {
    // The start of the last answer, not its end: it may be longer than the window.
    const last = log.lastElementChild;
    if (last) log.scrollTop = last.offsetTop - log.offsetTop - 8;
  }

  // On a tablet the page scrolls under the bird. It steps aside while it would lie on the middle
  // of a control, where a finger goes; the corner of the text field does not count.
  const CONTROLS = "main :is(button, input, textarea, select, summary)";
  const NEAR = 6; // px around the bird
  let looking = 0;
  function stepAside() {
    looking = 0;
    const b = opener.getBoundingClientRect();
    const covers = !phone.matches && b.width && [...document.querySelectorAll(CONTROLS)].some((control) => {
      const c = control.getBoundingClientRect();
      const x = c.left + c.width / 2, y = c.top + c.height / 2;
      return c.width && x > b.left - NEAR && x < b.right + NEAR && y > b.top - NEAR && y < b.bottom + NEAR;
    });
    opener.classList.toggle("aside", Boolean(covers));
  }
  function look() { looking ||= requestAnimationFrame(stepAside); }

  function link(to, cls, text) {
    const a = el("a", cls, text);
    a.href = to.url;
    if (/^https?:/.test(to.url)) { a.target = "_blank"; a.rel = "noopener"; }
    return a;
  }
  // "It is free [1]." with each [n] as a link to the page it comes from.
  function written(text, links) {
    const p = el("p", "help-text");
    text.split(/\[(\d+)\]/).forEach((part, i) => {
      const to = i % 2 ? links[part - 1] : null;
      if (i % 2 === 0) p.append(part);
      else if (to) {
        const a = link(to, "help-cite", part);
        a.setAttribute("aria-label", `Source ${part}: ${to.title}`);
        p.append(a);
      }
    });
    return p;
  }
  function answer(item) {
    const { reply, question } = item;
    const div = el("div", "help-a");
    div.append(written(reply.text, reply.links));
    if (reply.kind === "main_chat") {
      div.append(button("help-hand", "Ask in the main chat", () => handOver(reply.ask || question)));
    }
    const list = el("ul", "help-links");
    for (const to of reply.links) {
      const li = el("li");
      li.append(link(to, "", to.title));
      if (to.page) li.append(el("span", "", ` · ${to.page}`));
      if (reply.kind === "sections") li.append(el("p", "", to.excerpt));
      list.append(li);
    }
    if (reply.links.length) div.append(list);
    return div;
  }
  function draw() {
    log.replaceChildren();
    const hello = el("div", "help-a");
    hello.append(el("p", "help-text",
      `Hello, I am ${name}. This chat is for questions about ${product} itself: what it does, how to use ` +
      "it, where its figures come from and how it was built. I answer only from our own pages and show " +
      "you which ones. For a company's figures, please use the main chat."));
    if (!state.items.length) {
      const chips = el("div", "help-chips");
      for (const text of STARTERS) chips.append(button("", text, () => ask(text)));
      hello.append(chips);
    }
    log.append(hello);
    for (const item of state.items) {
      if (item.question) log.append(el("div", "help-q", item.question));
      log.append(item.reply ? answer(item) : el("div", "help-a", item.error));
    }
    clear.hidden = !state.items.length;
  }

  function handOver(question) {
    show(false);
    try { sessionStorage.setItem(HANDED_OVER, question); } catch (e) {}
    if (location.pathname === "/") dispatchEvent(new CustomEvent(HANDED_OVER, { detail: question }));
    else location.href = "/";
  }

  let asking = false;
  async function ask(question) {
    if (asking || question.length < 2) return;
    asking = send.disabled = clear.hidden = true;
    const before = state.items.filter((i) => i.reply);
    const previous = before.map((i) => i.question).slice(-3);
    const last = before.at(-1)?.reply; // so that "what does that mean?" can be understood
    const last_answer = last?.kind === "answer" ? last.text.slice(0, 2000) : "";
    log.querySelector(".help-chips")?.remove();
    log.append(el("div", "help-q", question), el("div", "help-a help-wait", "Looking at our pages …"));
    newest();
    const item = { question };
    try {
      const res = await fetch("/help", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, previous, last_answer }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) item.reply = data;
      else item.error = typeof data.detail === "string" ? data.detail : "This did not work. Please try again.";
    } catch (e) {
      item.error = "Network error. Please try again.";
    }
    state.items.push(item);
    save();
    asking = send.disabled = false;
    draw();
    newest();
  }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const question = input.value.trim();
    if (asking || question.length < 2) return; // keep what was typed
    input.value = "";
    if (phone.matches) box.focus(); // the keyboard makes room for the answer
    ask(question);
  });
  box.addEventListener("keydown", (e) => { if (e.key === "Escape") show(false); });

  addEventListener("DOMContentLoaded", () => {
    draw();
    box.hidden = !state.open;
    opener.hidden = state.open;
    place();
    phone.addEventListener("change", place);
    fit();
    for (const change of ["resize", "scroll"]) visualViewport.addEventListener(change, fit);
    if (state.open) newest();
    addEventListener("scroll", look, { capture: true, passive: true }); // also inside the chat
    addEventListener("resize", look);
    new ResizeObserver(look).observe(document.body); // an answer moves what is below it
  });
})();
