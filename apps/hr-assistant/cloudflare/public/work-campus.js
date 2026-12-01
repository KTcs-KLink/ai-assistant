const campusUrl = "https://klink-work-campus.skkuaws0229.chatgpt.site/?view=campus";
const openButton = document.getElementById("campus-open");
const panel = document.getElementById("campus-panel");
const returnButton = panel.querySelector("[data-campus-return]");
const workDesk = document.getElementById("work-desk");

const iframe = document.createElement("iframe");
iframe.className = "campus-panel-frame";
iframe.title = "3D 사무실 온보딩 실습";
iframe.referrerPolicy = "no-referrer";
iframe.setAttribute("sandbox", "allow-downloads allow-forms allow-pointer-lock allow-same-origin allow-scripts");
iframe.allowFullscreen = true;

openButton.addEventListener("click", () => {
  if (returnButton) {
    returnButton.textContent = workDesk.getClientRects().length ? "채팅으로 돌아가기" : "인사 업무로 돌아가기";
  }
  panel.showModal();
  iframe.src = campusUrl;
  panel.append(iframe);
});

panel.addEventListener("close", () => {
  if (!panel.open) iframe.remove();
});
