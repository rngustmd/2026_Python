import os
from fastapi import APIRouter
from fastapi.responses import RedirectResponse
router = APIRouter()   # 라우터 객체
# 서비스 메소드 가져오기
from Service import (
    ingest_files, search_chunks,
    rag_gemini, rag_chain, rag_agent,
    rag_pointer, delete_pointer, history_pointer)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


# 0) 프론트엔드 화면 : http://127.0.0.1:8000 -> static/index.html 로 이동
@router.get("/")
async def index():
    return RedirectResponse("/static/index.html")


# 6-5) 대화 내역 전체 조회 (화면 초기화 시 재조회)
@router.post("/pointer/history")
async def pointer_history(body: dict):
    return history_pointer(body['thread_id'])


# 6-4) 대화 기록 삭제
@router.post("/pointer/delete")
async def pointer_delete(body: dict):
    return delete_pointer(body['thread_id'])


# 6-3) 대화를 기억하는 에이전트
@router.post("/pointer")
async def pointer(body: dict):
    return rag_pointer(body['contents'], body['thread_id'])


# 5) 랭그래프 에이전트 (도구 2개 이상 실행)
@router.post("/agent")
async def agent(body: dict):
    return rag_agent(body['contents'])


# 4) 3) 결과는 같지만 AI 파이프라인(체인)
@router.post("/chain")
async def chain(body: dict):
    return rag_chain(body['contents'])


# 3) 질문 -> 청크 유사도 -> LLM API
@router.post("/rag")
async def rag(body: dict):
    return rag_gemini(body['contents'])


# 2) 질문 -> 청크 유사도 조회
@router.post("/search")
async def search(body: dict):
    contents = body['contents']
    results = search_chunks(contents)
    return {'질문': contents, '결과': results}


# 1) 사전 자료(data 폴더 txt) -> 벡터 저장
@router.post("/ingest")
async def ingest():
    return ingest_files()
