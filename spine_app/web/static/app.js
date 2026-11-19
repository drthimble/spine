// The app's own script, beside htmx: the "Copy" buttons, the ticks of a backup's parts, no poll
// of the run panel while text in it is selected, its "Copy" is in use or its "Output" is being
// pressed, and the run panel's folded output kept as the user set it across the poll, its state
// said to a screen reader when the poll changes it, and a summary not saved yet kept when the
// job ends. A file, no inline script, no inline handler, no text of its own: what a button says
// comes from its data- attributes, in the page's language. The listeners sit on the document,
// so they hold for the run panel htmx puts in anew every second.
(function () {
  "use strict";

  var COPIED_MS = 1500;     // how long a button says "Copied"

  // Whether the user opened (true) or closed (false) the run panel's output on this page; null
  // until they do, and the panel's own default holds (open only after an error or a cancel).
  var runOutOpen = null;

  // Whether a press on the run panel's "Output" goes on: from pointerdown until pointerup,
  // pointercancel (a press the browser took over), contextmenu (a right-click or Ctrl+click,
  // whose menu can swallow the pointerup; the poll would wait until the next click) or the
  // click.
  var pressOnRunOut = false;

  // Whether text inside the run panel (#run) is selected: replacing the panel would drop it.
  function selectionInRun() {
    var run = document.getElementById("run");
    var selection = window.getSelection();
    return run !== null && selection !== null && selection.rangeCount > 0 &&
      !selection.isCollapsed && selection.containsNode(run, true);
  }

  // The text an element shows: a field's (textarea, input) as it is now, typed in included;
  // any other element's text.
  function shownText(element) {
    return "value" in element ? element.value : element.textContent;
  }

  // The fallback without the Clipboard API: select the element's text and copy the selection.
  // Once copied the selection goes again; otherwise it stays, to copy by hand.
  function copyBySelection(element) {
    var field = "value" in element;
    var selection = window.getSelection();
    if (field) {
      element.select();
    } else {
      var range = document.createRange();
      range.selectNodeContents(element);
      selection.removeAllRanges();
      selection.addRange(range);
    }
    var done = false;
    try {
      done = document.execCommand("copy");
    } catch (error) {
      done = false;
    }
    if (done) {
      if (field) {
        element.setSelectionRange(element.value.length, element.value.length);
      } else {
        selection.removeAllRanges();
      }
    }
    return done;
  }

  // The button says its data-copied-label for a moment, then its data-copy-label again.
  function showCopied(button) {
    button.textContent = button.getAttribute("data-copied-label");
    button.setAttribute("data-copied", "");
    window.setTimeout(function () {
      button.textContent = button.getAttribute("data-copy-label");
      button.removeAttribute("data-copied");
    }, COPIED_MS);
  }

  // A button with data-copy="<id>" copies the text of the element with that id: the run
  // panel's output as shown, the command for the terminal, a field's text as typed.
  document.addEventListener("click", function (event) {
    var button = event.target instanceof Element ? event.target.closest("[data-copy]") : null;
    var element = button && document.getElementById(button.getAttribute("data-copy"));
    if (!element) {
      return;
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(shownText(element)).then(function () {
        showCopied(button);
      }, function () {
        if (copyBySelection(element)) {
          showCopied(button);
        }
      });
    } else if (copyBySelection(element)) {
      showCopied(button);
    }
  });

  // The ticks of a backup's parts. A form with data-needs-tick (the Backup card's "Download")
  // has its button locked while none of its boxes is ticked; the server refuses it as well. A
  // box with data-repreview (the restore preview's) sends its form as it changes, so the preview
  // follows the ticks; without JavaScript its "Update preview" button does that. Once sent, the
  // form's fieldset is locked until the new page is there: a second tick changed meanwhile would
  // abort the first request while the server still runs its preview, and the second would find
  // the runner held. The form's data is taken as it is sent, so locking it afterwards is safe;
  // a page the browser brings back from its cache (Back) is unlocked again.
  document.addEventListener("change", function (event) {
    var box = event.target;
    if (!(box instanceof HTMLInputElement) || box.type !== "checkbox" || box.form === null) {
      return;
    }
    var form = box.form;
    if (form.hasAttribute("data-needs-tick")) {
      var button = form.querySelector("button[type=submit]");
      if (button !== null) {
        button.disabled = form.querySelector("input[type=checkbox]:checked") === null;
      }
    }
    if (box.hasAttribute("data-repreview")) {
      if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
      } else {
        form.submit();
      }
      var fieldset = box.closest("fieldset");
      if (fieldset !== null) {
        fieldset.disabled = true;
        fieldset.setAttribute("data-sent", "");
      }
    }
  });
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) {
      return;
    }
    var sent = document.querySelectorAll("fieldset[data-sent]");
    for (var i = 0; i < sent.length; i++) {
      sent[i].disabled = false;
      sent[i].removeAttribute("data-sent");
    }
  });

  // htmx sends no request whose htmx:beforeRequest is cancelled; the poll tries again a second
  // later. So the run panel stays while text in it is selected, while the pointer is on its
  // "Copy" or a press on its "Output" goes on (a click whose press and release met two panels
  // would be lost) and while "Copy" says "Copied". Only the panel's own poll waits.
  // For "Output" only the press: the pointer rests on it after the click, and the output the
  // user opened to watch must go on.
  document.addEventListener("htmx:beforeRequest", function (event) {
    var run = document.getElementById("run");
    if (run === null || !run.contains(event.detail.elt)) {
      return;
    }
    if (selectionInRun() || document.querySelector("#run [data-copy]:hover") !== null ||
        pressOnRunOut ||
        document.querySelector("#run [data-copied]") !== null) {
      event.preventDefault();
    }
  });

  document.addEventListener("pointerdown", function (event) {
    if (event.target instanceof Element &&
        event.target.closest("#run details.run-out > summary") !== null) {
      pressOnRunOut = true;
    }
  });
  function pressEnded() {
    pressOnRunOut = false;
  }
  document.addEventListener("pointerup", pressEnded);
  document.addEventListener("pointercancel", pressEnded);
  document.addEventListener("contextmenu", pressEnded);
  document.addEventListener("click", pressEnded);

  // The user opened or closed the run panel's output. "toggle" does not bubble, so the
  // listener takes it in the capture phase. Setting the state on a new panel (below) fires
  // "toggle" too, with the state held already; so does a panel the page loads open (after an
  // error or a cancel), which is polled no more.
  document.addEventListener("toggle", function (event) {
    if (event.target instanceof Element && event.target.matches("#run details.run-out")) {
      runOutOpen = event.target.open;
    }
  }, true);

  // The panel htmx put in anew comes folded as the server renders it: give it the state the
  // user chose, if they chose one on this page. On htmx:afterSwap, right after the swap and
  // before the browser paints: htmx:afterSettle comes only after its settle delay (20 ms), and
  // until then an opened output would stand closed, once a second.
  // Once the job ends, the panel's answer loads the page anew (HX-Redirect). On a chat's page
  // whose summary field holds text not saved yet (typed in, or kept by a refused save:
  // data-unsaved) that would drop the text: the finished panel comes in instead (it polls no
  // more), and "Save", locked while the job ran, can be pressed again.
  document.addEventListener("htmx:beforeOnLoad", function (event) {
    var xhr = event.detail.xhr;
    var field = document.getElementById("body");
    if (!xhr || !xhr.getResponseHeader("HX-Redirect") || field === null ||
        (field.value === field.defaultValue && !field.hasAttribute("data-unsaved"))) {
      return;
    }
    event.preventDefault();
    var run = document.getElementById("run");
    if (run !== null) {
      run.outerHTML = xhr.responseText;
    }
    var save = field.form !== null ? field.form.querySelector("button[type=submit]") : null;
    if (save !== null) {
      save.disabled = false;
    }
  });

  // The live region beside the panel (#run-live, base.html, there while the job runs) says the
  // panel's state to a screen reader: set only when it changed, so it is said once, not every
  // second.
  document.addEventListener("htmx:afterSwap", function () {
    var details = document.querySelector("#run details.run-out");
    if (details !== null && runOutOpen !== null) {
      details.open = runOutOpen;
    }
    var live = document.getElementById("run-live");
    var state = document.querySelector("#run [data-state]");
    var said = state !== null ? state.textContent.trim() : "";
    if (live !== null && said !== "" && live.textContent !== said) {
      live.textContent = said;
    }
  });
})();
