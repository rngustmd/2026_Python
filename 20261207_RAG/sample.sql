-- Active: 1785826796143@@127.0.0.1@3306@mysql
# 1) 포스트그레 에서 pgvector 활성화 
create EXTENSION if not EXISTS vector;
# 2) 벡터 저장할 테이블 생성 
create table if not exists rag_chunks(
    id SERIAL PRIMARY KEY  , -- SERIAL <--> autoincrement
    chunk_no int ,          -- 청크번호 
    content text ,          -- 원문 
    embedding vector(768)   -- vector(차원) = 임베딩 모델의 출력 차원수 
);
# 3) 테이블 조회  
select * from rag_chunks;