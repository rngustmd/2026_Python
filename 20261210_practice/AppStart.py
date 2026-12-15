import os
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from Controller import router

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 0) 컨트롤러 라우터 연결
app = FastAPI()
app.include_router(router)

# 0-1) 프론트엔드 연결 : HTML 파일을 직접 열어도 REST 호출되도록 CORS 허용
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
# 0-2) static 폴더(html/css/js) 연결
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

# 1) fast api 실행
if __name__ == "__main__":
    uvicorn.run("AppStart:app",
                host="127.0.0.1",
                port=8000, reload=True)

# 실행확인 : 도커에서 PGVECTOR 실행
