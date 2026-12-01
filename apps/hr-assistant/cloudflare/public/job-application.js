const element = (id) => document.getElementById(id);
const form = element("application");
const message = element("job-result");
const id = location.pathname.split("/").at(-1);
const endpoint = "/api/open-recruitment/" + encodeURIComponent(id);

async function request(options) {
  const response = await fetch(endpoint, { ...options, cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail ?? "시연 채용 접수에 연결하지 못했어요.");
  return data;
}

function term(label, value) {
  const key = document.createElement("dt");
  const description = document.createElement("dd");
  key.textContent = label;
  description.textContent = value;
  element("job-info").append(key, description);
}

async function open() {
  const job = await request();
  element("job-title").textContent = "시연 채용 · " + job.title;
  element("job-meta").textContent = job.department + " · " + job.employment + " · " + job.opens_on + " ~ " + job.closes_on;
  term("주요 업무", job.duties);
  term("지원 요건", job.requirements);
  term("제출 자료", job.documents);
  form.hidden = !job.accepting;
  if (!job.accepting) message.textContent = "현재 접수 기간을 확인해 주세요.";
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const data = await request({ method: "POST", body: new FormData(form) });
    message.textContent = "시연 지원서가 접수되었습니다. 접수 번호 " + data.id;
    form.reset();
    form.hidden = true;
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

open().catch((error) => { message.textContent = error.message; });
