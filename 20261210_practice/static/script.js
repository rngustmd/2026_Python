const API = "http://127.0.0.1:8000";

// 공통: POST 요청 (수업 REST 형식 { contents: ... })
async function post(url, contents, extra) {
  const body = Object.assign({ contents: contents }, extra || {});
  const res = await fetch(API + url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error("서버 오류 " + res.status);
  }
  return res.json();
}

// ---------------- REST 1) 사전 자료 임베딩 ----------------
document.getElementById("btnIngest").addEventListener("click", async (e) => {
  const btn = e.target;
  const box = document.getElementById("ingestResult");
  btn.disabled = true;
  box.textContent = "임베딩 중...";
  try {
    const data = await post("/ingest", "");
    box.innerHTML = `저장 완료: 청크 ${data["저장건수"]}개<br>` +
      data["파일"].map((f) => "· " + f).join("<br>");
  } catch (err) {
    box.textContent = "실패: " + err.message;
  }
  btn.disabled = false;
});

// ---------------- REST 2) 청크 유사도 조회 ----------------
document.getElementById("btnSearch").addEventListener("click", async () => {
  const query = document.getElementById("searchInput").value.trim();
  const box = document.getElementById("searchResult");
  if (!query) return;
  box.innerHTML = "검색 중...";
  try {
    const data = await post("/search", query);
    box.innerHTML = "";
    if (data["결과"].length === 0) {
      box.innerHTML = "<div class='result'>결과 없음 (REST 1을 먼저 실행하세요)</div>";
      return;
    }
    data["결과"].forEach((r) => {
      const div = document.createElement("div");
      div.className = "search-item";
      div.innerHTML = `<span class="score">${r["유사도"]}</span><b>${r["출처"]}</b> (청크 ${r["청크번호"]})<br>${r["원문"]}`;
      box.appendChild(div);
    });
  } catch (err) {
    box.innerHTML = "<div class='result'>실패: " + err.message + "</div>";
  }
});

// ---------------- 챗봇 (REST 3 / 4 / 5) ----------------
const chatBox = document.getElementById("chatBox");
const questionInput = document.getElementById("questionInput");

function addMessage(text, who) {
  const div = document.createElement("div");
  div.className = "msg " + who;
  div.textContent = text;
  chatBox.appendChild(div);
  chatBox.scrollTop = chatBox.scrollHeight;
  return div;
}

async function sendQuestion() {
  const question = questionInput.value.trim();
  if (!question) return;

  const url = document.querySelector("input[name='mode']:checked").value;
  addMessage(question, "user");
  questionInput.value = "";

  const loading = addMessage("답변을 만드는 중...", "bot loading");
  const btn = document.getElementById("btnAsk");
  btn.disabled = true;

  try {
    // REST 6) 은 thread_id 를 같이 보내서 이전 대화를 이어감
    const data = await post(url, question, { thread_id: threadId });
    loading.className = "msg bot";
    loading.textContent = data["답변"];

    // REST 5) 사용한 도구 표시
    if (data["사용도구"] && data["사용도구"].length > 0) {
      const tools = document.createElement("div");
      tools.className = "tools";
      data["사용도구"].forEach((t) => {
        const badge = document.createElement("span");
        badge.className = "tool-badge";
        badge.textContent = "🔧 " + t["도구"];
        badge.title = JSON.stringify(t["입력값"]);   // 마우스 올리면 입력값 보기
        tools.appendChild(badge);
      });
      loading.appendChild(tools);
    }

    // REST 3, 4) 참고 문서 표시
    if (data["참고문서"] && data["참고문서"].length > 0) {
      const refs = document.createElement("div");
      refs.className = "refs";
      refs.textContent = "참고 문서: " + data["참고문서"]
        .map((r) => `${r["출처"]}(유사도 ${r["유사도"]})`).join(", ");
      loading.appendChild(refs);
    }
  } catch (err) {
    loading.className = "msg bot";
    loading.textContent = "오류가 났어요: " + err.message;
  }

  btn.disabled = false;
  chatBox.scrollTop = chatBox.scrollHeight;
}

document.getElementById("btnAsk").addEventListener("click", sendQuestion);
questionInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendQuestion();
});

// 예시 질문 버튼 누르면 입력창에 넣기
document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    questionInput.value = chip.textContent;
    questionInput.focus();
  });
});


// ---------------- REST 6) 대화 기억 / 화면 초기화 시 재조회 ----------------
// thread_id : 브라우저에 저장해 두고 새로고침해도 같은 값을 사용
function loadThreadId() {
  let id = null;
  try {
    id = localStorage.getItem("thread_id");
  } catch (e) {}
  if (!id) {
    id = "user-" + Date.now();
    try {
      localStorage.setItem("thread_id", id);
    } catch (e) {}
  }
  return id;
}

let threadId = loadThreadId();
const threadInfo = document.getElementById("threadInfo");

function showThreadInfo(count) {
  threadInfo.textContent = `세션ID: ${threadId} · 저장된 메시지 ${count}개`;
}

// 6-5) 화면이 열릴 때(새로고침 포함) 1번 실행해서 지난 대화 다시 그리기
async function loadHistory() {
  try {
    const data = await post("/pointer/history", "", { thread_id: threadId });
    data["대화목록"].forEach((m) => {
      addMessage(m["내용"], m["역할"] === "user" ? "user" : "bot");
    });
    showThreadInfo(data["총메시지수"]);
  } catch (err) {
    threadInfo.textContent = "대화 내역을 불러오지 못했어요: " + err.message;
  }
}

// 6-4) 대화 초기화 : DB 기록 삭제 + 새 세션ID 발급 + 화면 비우기
document.getElementById("btnReset").addEventListener("click", async () => {
  try {
    await post("/pointer/delete", "", { thread_id: threadId });
  } catch (err) {}
  threadId = "user-" + Date.now();
  try {
    localStorage.setItem("thread_id", threadId);
  } catch (e) {}
  chatBox.innerHTML = '<div class="msg bot">대화를 초기화했어요. 새로 질문해 주세요.</div>';
  showThreadInfo(0);
});

loadHistory();
