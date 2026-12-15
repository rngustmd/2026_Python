import uvicorn
from fastapi import FastAPI
from Controller import router
# 0) 컨트롤러 라우터 연결
app = FastAPI() 
app.include_router( router )
# 1) fast api 실행
if __name__ == "__main__":
    uvicorn.run("AppStart:app",
                host="127.0.0.1",
                port=8000,reload=True )

# 실행확인 : 도커에서 PGVECTOR 실행
# 