(() => {
  const path = location.pathname.replace(/\/$/, "");
  const panel = document.getElementById("auth-content");
  const registering = path === "/register";
  const programs = ["BSIT", "BSCS", "BSBA", "BSED", "BSN"];
  const years = ["1st Year", "2nd Year", "3rd Year", "4th Year", "Alumni"];

  if (!registering && path !== "/login") {
    location.replace("/login");
    return;
  }

  const options = (values) => values.map((value) => '<option>' + value + '</option>').join("");
  const registrationFields = registering ?
    '<label>Full name<input name="name" autocomplete="name" maxlength="120" required></label>' +
    '<div class="auth-fields"><label>Course / program<select name="course" required>' +
    '<option value="">Select program</option>' + options(programs) + '</select></label>' +
    '<label>Year level<select name="yearLevel" required><option value="">Select year</option>' +
    options(years) + '</select></label></div>' : "";

  panel.innerHTML = [
    '<div class="auth-form-card">',
    '<p class="auth-product">DOC-SECURE</p>',
    registering ? '<h2>Create your student account</h2>' : '<h2>Sign in</h2>',
    registering ? '<p>Use your university student number to register.</p>' :
      '<p>Access your student, cashier, or registrar workspace.</p>',
    '<form id="auth-form">',
    registering ? '<label>Student number<input name="identifier" autocomplete="username" placeholder="2023-00145" pattern="[0-9]{4}-[0-9]{5}" maxlength="10" required></label>' :
      '<label>Student number or username<input name="identifier" autocomplete="username" maxlength="80" required></label>',
    registrationFields,
    registering ? '<label>Password <small>At least 8 characters</small><input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="200" required></label>' :
      '<label>Password<input name="password" type="password" autocomplete="current-password" maxlength="200" required></label>',
    registering ? '<label>Confirm password<input name="confirmPassword" type="password" autocomplete="new-password" maxlength="200" required></label>' : "",
    '<button class="auth-submit" type="submit">' + (registering ? "Create student account" : "Sign in") + '</button>',
    '<p class="auth-error" role="alert"></p></form>',
    registering ? '<p class="auth-switch">Already registered? <a href="/login">Sign in</a></p>' :
      '<p class="auth-switch">New student? <a href="/register">Create a student account</a></p>',
    '</div>'
  ].join("");

  const form = document.getElementById("auth-form");
  const button = form.querySelector("button");
  const error = form.querySelector(".auth-error");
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
