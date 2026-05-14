function checkPassword() {
    const password = document.getElementById("password").value;
    const message = document.getElementById("message");
    const button = document.getElementById("submitBtn");
  
    const strongPassword = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&])[A-Za-z\d@$!%*?&]{8,}$/;
  
    if (password.length < 8) {
      message.textContent = "❌ Minimum 8 characters required";
      message.style.color = "red";
      button.disabled = true;
    } 
    else if (!strongPassword.test(password)) {
      message.textContent = "⚠️ Weak password";
      message.style.color = "orange";
      button.disabled = true;
    } 
    else {
      message.textContent = "✅ Strong password";
      message.style.color = "green";
      button.disabled = false;
    }
}
  