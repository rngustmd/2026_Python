import os
import glob
from datetime import datetime, timedelta

# 0) 공통 모델
import onnxruntime as ort
import numpy as np
from transformers import AutoTokenizer
from langchain_text_splitters import RecursiveCharacterTextSplitter

BASE_DIR = os.path.dirname(os.path.abspath(__file__))   # 이 파일이 있는 폴더 (20261210_practice)
DATA_DIR = os.path.join(BASE_DIR, "data")                # 사전 자료 txt 폴더

# model.onnx 는 한 단계 위 폴더(2026_Python)에 있음
session = ort.InferenceSession(os.path.join(BASE_DIR, "..", "model.onnx"))
tokenizer = AutoTokenizer.from_pretrained('jhgan/ko-sroberta-multitask')
splitter = RecursiveCharacterTextSplitter(chunk_size=150, chunk_overlap=25, separators=['\n\n', '\n', '.', ' ', ''])


# 0-1) 토큰나이즈/임베딩/평균풀링
def get_embedding(chunks):
    encoded = tokenizer(chunks, padding=True, truncation=True, max_length=128, return_tensors='np')
    onnx_inputs = {'input_ids': encoded['input_ids'].astype(np.int64),
                   'attention_mask': encoded['attention_mask'].astype(np.int64)}
    embedding = session.run(None, onnx_inputs)[0]
    mask_expanded = np.expand_dims(onnx_inputs['attention_mask'], axis=-1).astype(np.float32)
    sum_embeded = np.sum(embedding * mask_expanded, axis=1)
    sum_mask = np.clip(np.sum(mask_expanded, axis=1), a_min=1e-9, a_max=None)
    chunk_vectors = sum_embeded / sum_mask
    return chunk_vectors


# 0-2) 벡터 DB 연동
import psycopg2
from pgvector.psycopg2 import register_vector
DB_CONFIG = {'host': '127.0.0.1', 'port': 5432, 'dbname': 'mydb', 'user': 'root', 'password': "1234"}

# 수업 때 만든 rag_chunks 테이블과 섞이지 않도록 새 테이블 사용
TABLE = "logistics_chunks"


def create_table():
    conn = psycopg2.connect(**DB_CONFIG)
    with conn.cursor() as cur:
        cur.execute("create extension if not exists vector")
        cur.execute(f"""create table if not exists {TABLE}(
                            id serial primary key,
                            chunk_no int,
                            source varchar(100),
                            content text,
                            embedding vector(768) )""")
    conn.commit()
    conn.close()


# 3) LLM 설정
from langchain_google_genai import ChatGoogleGenerativeAI
GEMINI_API_KEY = ""   # 발급받은 키 입력 (깃에 올리기 전에 지우기)
LLM = ChatGoogleGenerativeAI(
    model="gemini-3.5-flash-lite",
    google_api_key=GEMINI_API_KEY,
    temperature=0.0
)


# ============================================================
# REST 1) 사전 자료 임베딩 : data 폴더의 txt 파일 -> 청킹 -> 임베딩 -> 벡터 DB 저장
# ============================================================
def ingest_files():
    create_table()
    conn = psycopg2.connect(**DB_CONFIG)
    register_vector(conn)
    with conn.cursor() as cur:
        cur.execute(f"delete from {TABLE}")   # 여러 번 눌러도 중복 저장되지 않도록 비우고 시작
        chunk_no = 0
        files = []
        for path in sorted(glob.glob(os.path.join(DATA_DIR, "*.txt"))):
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            source = os.path.basename(path)
            chunks = splitter.split_text(content)    # 1. 청킹
            vectors = get_embedding(chunks)          # 2. 임베딩
            rows = []
            for i in range(len(chunks)):
                chunk_no += 1
                rows.append((chunk_no, source, chunks[i], vectors[i]))
            cur.executemany(f"insert into {TABLE}(chunk_no, source, content, embedding) values(%s, %s, %s, %s)", rows)
            files.append(source)
    conn.commit()
    conn.close()
    return {"저장건수": chunk_no, "파일": files}


# ============================================================
# REST 2) 질문 -> 청크 유사도 조회
# ============================================================
def search_chunks(contents):
    vector = get_embedding([contents])[0]
    conn = psycopg2.connect(**DB_CONFIG)
    register_vector(conn)
    with conn.cursor() as cur:
        cur.execute(f"""select chunk_no, source, content, 1 - (embedding <=> %s)
                        from {TABLE} order by embedding <=> %s limit 3""", (vector, vector))
        rows = cur.fetchall()
    conn.close()
    return [{'청크번호': row[0], '출처': row[1], '원문': row[2], '유사도': round(float(row[3]), 4)}
            for row in rows]


def make_content_text(results):
    content_text = ""
    for r in results:
        content_text += f"-[청크 {r['청크번호']} 출처:{r['출처']} 유사도:{r['유사도']} 원문:{r['원문']} ] \n"
    return content_text


# ============================================================
# REST 3) 질문 -> 청크 유사도 -> LLM 답변
# ============================================================
def rag_gemini(contents):
    results = search_chunks(contents)
    content_text = make_content_text(results)
    prompt_text = f""" 너는 한빛택배 안내 챗봇이다. 아래 [참고 문서] 만을 근거로 사용자의 [질문] 에 정확하게 답변한다.
    참고 문서에 없는 내용은 추측하지 말고 '제공된 문서에서 관련 정보를 찾을 수 없습니다'라고 답변한다.
    [참고 문서] {content_text}
    [질문] {contents}"""
    response = LLM.invoke(prompt_text)
    answer = response.content
    if isinstance(answer, list):
        answer = answer[0]['text']
    return {'질문': contents, '답변': answer, '참고문서': results}


# ============================================================
# REST 4) 3)과 같은 결과를 체인(파이프라인)으로
# ============================================================
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser
rag_prompt = ChatPromptTemplate.from_messages([
    ("system", "너는 한빛택배 안내 챗봇이다. 아래 [참고 문서] 만을 근거로 사용자의 [질문] 에 정확하게 답변한다."
               "참고 문서에 없는 내용은 추측하지 말고 '제공된 문서에서 관련 정보를 찾을 수 없습니다'라고 답변한다."
               "[참고 문서] {content_text}"),
    ("human", "{contents}")
])
lang_chain = rag_prompt | LLM | StrOutputParser()


def rag_chain(contents):
    results = search_chunks(contents)
    content_text = make_content_text(results)
    answer = lang_chain.invoke({'content_text': content_text, 'contents': contents})
    return {'질문': contents, '답변': answer, '참고문서': results}


# ============================================================
# REST 5) 랭그래프 에이전트 : 도구 3개
# ============================================================
from langchain_core.tools import tool


# 도구1) 자료 검색
@tool
def search_rag(contents: str) -> str:
    """택배 이용 안내 문서(부피무게 개념, 요금표, 포장 방법, 접수 금지 품목, 배송 기간, 파손·분실 보상)에서
    질문과 관련된 내용을 찾을 때 사용합니다. 개념 설명이나 규정을 물어보면 이 도구를 사용합니다."""
    results = search_chunks(contents)
    content_text = ""
    for r in results:
        if r['유사도'] >= 0.35:   # 유사도 35% 이상만 사용
            content_text += f"-[청크 {r['청크번호']} 출처:{r['출처']} 유사도:{r['유사도']} 원문:{r['원문']} ] \n"
    if content_text == "":
        return "제공된 문서에서 관련 정보를 찾을 수 없습니다."
    return content_text


# 도구2) 택배 요금 계산
@tool
def calc_shipping_fee(width_cm: float, length_cm: float, height_cm: float, weight_kg: float, region: str = "일반") -> str:
    """상자의 가로·세로·높이(cm)와 실제 무게(kg)로 택배 요금을 계산할 때 사용합니다.
    region 은 '일반', '제주', '도서산간' 중 하나입니다."""
    if width_cm + length_cm + height_cm > 160 or max(width_cm, length_cm, height_cm) > 100:
        return "세 변의 합이 160cm를 넘거나 한 변이 100cm를 넘어서 일반 택배로 접수할 수 없습니다."

    volume_weight = width_cm * length_cm * height_cm / 6000   # 부피무게
    charge_weight = max(weight_kg, volume_weight)             # 청구무게 = 둘 중 큰 값

    if charge_weight <= 2:
        fee = 4000
    elif charge_weight <= 5:
        fee = 5000
    elif charge_weight <= 10:
        fee = 6500
    elif charge_weight <= 20:
        fee = 8000
    elif charge_weight <= 30:
        fee = 10000
    else:
        return f"청구무게가 {charge_weight:.1f}kg으로 30kg을 넘어서 일반 택배로 접수할 수 없습니다."

    if region == "제주":
        extra_fee = 3000
    elif region == "도서산간":
        extra_fee = 5000
    else:
        extra_fee = 0
    return (f"부피무게 {volume_weight:.1f}kg, 실제무게 {weight_kg}kg -> 청구무게 {charge_weight:.1f}kg / "
            f"기본요금 {fee}원 + 지역 추가요금 {extra_fee}원 = 총 {fee + extra_fee}원")


# 도구3) 도착 예정일 계산
@tool
def calc_delivery_date(region: str = "일반", ship_date: str = "") -> str:
    """택배를 보내는 날짜 기준으로 도착 예정일을 계산할 때 사용합니다.
    region 은 '일반', '제주', '도서산간' 중 하나이고,
    ship_date 는 'YYYY-MM-DD' 형식이며 비워 두면 오늘 기준으로 계산합니다."""
    if ship_date:
        start = datetime.strptime(ship_date, "%Y-%m-%d")
    else:
        start = datetime.now()
        if start.hour >= 18:   # 오후 6시 이후 접수는 다음 날 접수
            start = start + timedelta(days=1)
    while start.weekday() >= 5:   # 토(5), 일(6) 접수는 월요일 접수
        start = start + timedelta(days=1)

    if region == "제주":
        need_days = 2
    elif region == "도서산간":
        need_days = 3
    else:
        need_days = 1

    day = start
    count = 0
    while count < need_days:
        day = day + timedelta(days=1)
        if day.weekday() < 5:   # 월~금만 영업일
            count += 1

    week = ['월', '화', '수', '목', '금', '토', '일']
    return (f"접수일 {start.strftime('%Y-%m-%d')}({week[start.weekday()]}) -> "
            f"도착 예정일 {day.strftime('%Y-%m-%d')}({week[day.weekday()]}), {region} 지역 {need_days}영업일")


tools = [search_rag, calc_shipping_fee, calc_delivery_date]
LLM_WITH_TOOLS = LLM.bind_tools(tools)

# 5-2) 랭그래프 구성
from langchain_core.messages import SystemMessage, HumanMessage
from langgraph.graph import StateGraph, MessagesState, START
from langgraph.prebuilt import ToolNode, tools_condition


def agent_node(state):
    sys_msg = SystemMessage(content="""한빛택배 고객 응대 AI 에이전트입니다.
    - 개념이나 규정은 search_rag 도구로 문서를 찾아서 답변하세요.
    - 요금은 calc_shipping_fee, 도착일은 calc_delivery_date 도구로 계산하세요. 직접 계산하지 마세요.
    - 질문에 여러 가지를 물어보면 필요한 도구를 모두 사용하세요.
    - 문서 검색 결과가 없으면 추측하지 말고 찾을 수 없다고 답변하세요.""")
    response = LLM_WITH_TOOLS.invoke([sys_msg] + state['messages'])
    return {"messages": [response]}


workflow = StateGraph(MessagesState)
workflow.add_node('agent', agent_node)
workflow.add_node('tools', ToolNode(tools))
workflow.add_edge(START, 'agent')
workflow.add_conditional_edges('agent', tools_condition)   # 도구 호출이 있으면 tools, 없으면 종료
workflow.add_edge('tools', 'agent')                        # 도구 결과를 가지고 다시 agent 로
agent_graph = workflow.compile()


# 5-3) 랭그래프 서비스 실행
def rag_agent(contents):
    result = agent_graph.invoke(
        {"messages": [HumanMessage(content=contents)]},
        config={"recursion_limit": 10}
    )
    # 어떤 도구를 썼는지 모으기 (프론트에서 표시)
    used_tools = []
    for m in result['messages']:
        if hasattr(m, 'tool_calls') and m.tool_calls:
            for tc in m.tool_calls:
                used_tools.append({'도구': tc['name'], '입력값': tc['args']})

    answer = result['messages'][-1].content
    if isinstance(answer, list):
        answer = answer[0]['text']
    return {'질문': contents, '답변': answer, '사용도구': used_tools}


# ============================================================
# REST 6) 채팅 상태를 기억하는 에이전트
# 설치: pip install langgraph-checkpoint-postgres "psycopg[binary]"
# ============================================================
# 6-1) 데이터베이스 연결 (psycopg 3버전, DB_CONFIG 는 0-2 와 같은 값)
from psycopg import Connection
from psycopg.rows import dict_row
pg_conn = Connection.connect(**DB_CONFIG, autocommit=True, row_factory=dict_row)

# 6-2) 대화 상태를 DB 에 저장하는 체크포인터
from langgraph.checkpoint.postgres import PostgresSaver
memory = PostgresSaver(pg_conn)
memory.setup()   # 최초 실행 시 checkpoints 등 테이블 자동 생성
chat_agent_graph = workflow.compile(checkpointer=memory)


def get_text(msg):
    """AI 메시지 content 가 리스트로 올 때 글자만 꺼내기"""
    if isinstance(msg.content, list):
        text = ""
        for c in msg.content:
            if isinstance(c, dict) and c.get('type') == 'text':
                text += c.get('text', '')
        return text
    return msg.content


# 6-3) 대화 이어가기 : thread_id 별로 이전 대화를 기억
def rag_pointer(contents, thread_id: str):
    result = chat_agent_graph.invoke(
        {'messages': [HumanMessage(content=contents)]},
        config={'configurable': {'thread_id': thread_id}, 'recursion_limit': 10}
    )
    messages = result['messages']

    # 이번 질문 이후에 사용한 도구만 모으기 (마지막 human 메시지 뒤부터)
    last_human = 0
    for i in range(len(messages)):
        if messages[i].type == 'human':
            last_human = i
    used_tools = []
    for m in messages[last_human:]:
        if hasattr(m, 'tool_calls') and m.tool_calls:
            for tc in m.tool_calls:
                used_tools.append({'도구': tc['name'], '입력값': tc['args']})

    answer = get_text(messages[-1])
    return {'세션ID': thread_id, '질문': contents, '답변': answer, '사용도구': used_tools}


# 6-4) 대화 기록 삭제
def delete_pointer(thread_id: str):
    memory.delete_thread(thread_id)
    return {'상태': '삭제완료'}   # 수업 코드의 { '상태' , '삭제완료' } 는 set 이라서 : 로 수정


# 6-5) 대화 내역 전체 조회 : 화면이 초기화(새로고침)되면 최초 1번 실행
def history_pointer(thread_id: str):
    config = {"configurable": {'thread_id': thread_id}}
    state = chat_agent_graph.get_state(config)
    if not state.values or 'messages' not in state.values:
        return {'총메시지수': 0, '대화목록': []}

    history = []
    for msg in state.values['messages']:
        if msg.type == 'human':
            history.append({'역할': 'user', '내용': msg.content})
        elif msg.type == 'ai':
            text = get_text(msg)
            if text:   # 도구만 호출하고 글자가 없는 중간 메시지는 제외
                history.append({'역할': 'assistant', '내용': text})
    return {'총메시지수': len(history), '대화목록': history}
