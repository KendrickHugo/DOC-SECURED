(() => {
  const path = location.pathname.replace(/\/$/, "");
  const panel = document.getElementById("auth-content");
  const registering = path === "/register";
  const years = ["1st Year", "2nd Year", "3rd Year", "4th Year", "Alumni"];

  if (!registering && path !== "/login") {
    location.replace("/login");
    return;
  }

  const options = (values) => values.map((value) => '<option>' + value + '</option>').join("");
  const registrationFields = registering ?
    '<label>Full name<input name="name" autocomplete="name" maxlength="120" required></label>' +
    '<label>Course / program<select name="course" required disabled>' +
    '<option value="">Loading programs…</option></select></label>' +
    '<label>Year level<select name="yearLevel" required><option value="">Select year</option>' +
    options(years) + '</select></label>' : "";

  function passwordField(name, label, newPassword) {
    const hint = newPassword && name === "password" ? '<small>At least 8 characters</small>' : "";
    const autocomplete = newPassword ? "new-password" : "current-password";
    const minimum = newPassword ? ' minlength="8"' : "";
    return '<div class="auth-password"><label for="' + name + '">' + label + hint + '</label>' +
      '<div class="auth-password-control"><input id="' + name + '" name="' + name +
      '" type="password" autocomplete="' + autocomplete + '"' + minimum + ' maxlength="200" required>' +
      '<button type="button" class="auth-password-toggle" aria-controls="' + name +
      '" aria-label="Show ' + label.toLowerCase() + '">Show</button></div></div>';
  }

  panel.innerHTML = [
    '<div class="auth-form-card">',
    registering ? '<h2>Create your student account</h2>' : '<h2>Sign in</h2>',
    registering ? '<p>Use your university student number to register.</p>' :
      '<p>Access your student, cashier, or registrar workspace.</p>',
    '<form id="auth-form">',
    registering ? '<label>Student number<input name="identifier" autocomplete="username" inputmode="numeric" placeholder="2022000543" pattern="[0-9]{10}" title="Enter exactly 10 digits" maxlength="10" required></label>' :
      '<label>Student number or username<input name="identifier" autocomplete="username" maxlength="80" required></label>',
    registrationFields,
    passwordField("password", "Password", registering),
    registering ? passwordField("confirmPassword", "Confirm password", true) : "",
    '<button class="auth-submit" type="submit">' + (registering ? "Create student account" : "Sign in") + '</button>',
    '<p class="auth-error" role="alert"></p></form>',
    registering ? '<p class="auth-switch">Already registered? <a href="/login">Sign in</a></p>' :
      '<p class="auth-switch">New student? <a href="/register">Create a student account</a></p>',
    '</div>'
  ].join("");

  const form = document.getElementById("auth-form");
  const button = form.querySelector(".auth-submit");
  for (const toggle of form.querySelectorAll(".auth-password-toggle")) {
    toggle.addEventListener("click", () => {
      const name = toggle.getAttribute("aria-controls");
      const field = form.elements[name];
      const show = field.type === "password";
      field.type = show ? "text" : "password";
      toggle.textContent = show ? "Hide" : "Show";
      const label = name === "password" ? "password" : "confirmation password";
      toggle.setAttribute("aria-label", toggle.textContent + " " + label);
    });
  }
  const error = form.querySelector(".auth-error");
  if (registering) {
    const course = form.elements.course;
    button.disabled = true;
    fetch("/api/auth/programs", { cache: "no-store" })
      .then((response) => {
        if (!response.ok) throw new Error("Could not load programs.");
        return response.json();
      })
      .then((groups) => {
        course.options[0].textContent = "Select your program";
        for (const [school, programs] of Object.entries(groups)) {
          const group = document.createElement("optgroup");
          group.label = school;
          for (const program of programs) {
            const option = document.createElement("option");
            option.value = program;
            option.textContent = program;
            group.append(option);
          }
          course.append(group);
        }
        course.disabled = false;
        button.disabled = false;
      })
      .catch(() => {
        course.options[0].textContent = "Programs unavailable";
        error.textContent = "Could not load the list of programs. Reload the page to try again.";
      });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const values = Object.fromEntries(new FormData(form));
    if (registering && values.password !== values.confirmPassword) {
      error.textContent = "The passwords must match.";
      form.elements.confirmPassword.focus();
      return;
    }
    button.disabled = true;
    try {
      const response = await fetch(registering ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(values),
        cache: "no-store"
      });
      const result = await response.json();
      if (!response.ok) {
        error.textContent = typeof result.detail === "string" ? result.detail : "Check the information you entered.";
        return;
      }
      location.replace(result.redirect);
    } catch {
      error.textContent = "Could not reach the document services API. Try again.";
    } finally {
      button.disabled = false;
    }
  });
  fetch("/api/session/me", { cache: "no-store" })
    .then((response) => response.ok ? response.json() : null)
    .then((session) => { if (session) location.replace(session.redirect); })
    .catch(() => {});
})();
