const preview = document.documentElement.dataset.preview === "1";
const deskURL = document.documentElement.dataset.desk;

async function getJSON(path) {
  const response = await fetch(path);
  return response.json();
}

async function post(path, body = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  return response.json();
}
