# 0) 공통 모델 
import onnxruntime as ort 
import numpy as np
session = ort.InferenceSession( "model.onnx")
from transformers import AutoTokenizer
from langchain_text_splitters import RecursiveCharacterTextSplitter
tokenizer =  AutoTokenizer.from_pretrained('jhgan/ko-sroberta-multitask') 
splitter = RecursiveCharacterTextSplitter(chunk_size=150 , chunk_overlap=25, separators=['\n\n','\n','.',' ',''])

# 0-1) 토큰나이즈/임베딩/평균풀링
def get_embedding( chunks ) :
    encoded = tokenizer( chunks , padding=True , truncation=True , max_length=128, return_tensors='np' )
    onnx_inputs = {   'input_ids' : encoded['input_ids'].astype( np.int64 ), 'attention_mask': encoded['attention_mask'].astype( np.int64 ) }
    embedding = session.run( None , onnx_inputs )[0]  
    mask_expanded = np.expand_dims( onnx_inputs['attention_mask'] , axis = -1 ).astype( np.float32 )
    sum_embeded = np.sum( embedding * mask_expanded,axis=1)
    sum_mask = np.clip( np.sum( mask_expanded, axis=1 )  , a_min=1e-9 , a_max=None )
    chunk_vectors = sum_embeded / sum_mask 
    return chunk_vectors # 벡터값 반환한다. 

# 0-2) 벡터 DB 연동 , pip install psycopg2-binary pgvector
import psycopg2
from pgvector.psycopg2 import register_vector
DB_CONFIG = { 'host':'127.0.0.1', 'port':5432, 'dbname':'mydb','user':'root','password':"1234" }

# 3) LLM API 호출하여 RAG 
# 제미나이 모델 API 설치, pip install langchain_google_genai 
from langchain_google_genai import ChatGoogleGenerativeAI
# 3-1) 키 발급( 강의자료 참고 )
GEMINI_API_KEY = ""
# 3-2) 모델 설정
LLM = ChatGoogleGenerativeAI(
    model = "gemini-3.5-flash-lite",
    google_api_key = GEMINI_API_KEY, 
    temperature=0.0 # 창의성 억제 0으로 하여금 내부 자료만 참고  
)
# 3-3) RAG 서비스 
def rag_gemini( contents ) : 
    results = search_chunks( contents ) # 1. LLM 참고할 유사한 청크 찾기 
    # 2. 청크자료 정리 - 유사도,원문,출처 포함하면 좋다. 
    content_text = ""
    for r in results :
        content_text += f'-[청크 {r['청크번호']} 유사도:{r['유사도']} 원문:{r['원문']} ] \n'
    # 3. 프롬프트 작성
    prompt_text = f""" 아래 [참고 문서] 만을 근거로 사용자의 [질문] 에 정확하게 답변한다.
    참고 문서에 없는 내용은 추측하지 말고 '제공된 문서에서 관련 정보를 찾을 수 없습니다'라고 답변한다.
    [참고 문서] {content_text}
    [질문] { contents }"""
    # 4. LLM 실행 ,  
    response  = LLM.invoke( prompt_text )   # LLM 실행 , response = LLM.invoke( 프롬프트 )  
    answer = response.content[0]['text']               # LLM 답변 , response.content[0]['text']
    return {'질문' : contents , '답변':answer , '참고문서' : results }

# 2) 유사도 조회 
def search_chunks( contents ) :
    # 0) 질문은 하나라서 2차원리스트 전달하고 1개만 받는다.
    vector = get_embedding( [contents] )[0] 
    # 1. DB 연동 <--> conn
    conn = psycopg2.connect( **DB_CONFIG )
    register_vector(conn)
    # 2. SQL 조작 <--> Prepared 
    with conn.cursor() as cur :
        # cur.execute( SQL , (값) )
        # 기존임베딩 <=> 비교임베딩 , 유사도 기호 ,  1:높음. 0:낮음.
        cur.execute(
            """ select chunk_no, content, 1 - ( embedding <=> %s )
             from rag_chunks order by embedding <=> %s limit 3
            """, ( vector , vector )  )
    # 3. SQL 결과 <--> ResultSet 
        rows = cur.fetchall() 
    conn.close()
    # 4. 반환 # 조회된 레코드들을 리스트내포 로 딕서너리 리스트 
    # row[0] : 현재 반복중인 레코드들의 첫번째 열 , row[1] = 두번째 열 , :row[2] = 세번째 열 
    return [ {  '청크번호':row[0], '원문':row[1],
            '유사도':row[2]  } for row in rows  ]

# 1) 원문 -> 벡터 저장 서비스 
def ingest_doc( content ) :
    chunks = splitter.split_text( content ) # 1. 청킹 
    vectors = get_embedding( chunks ) # 2. 토큰나이즈/임베딩/평균풀링
    # 3. 벡터 DB 연동
    conn = psycopg2.connect( **DB_CONFIG )  
    register_vector( conn )
    # 4. SQL 작성 
    # # DAO: 연결Conn -> 조작Prepared -> 결과ResultSet 
    # # py: 연결Conn -> 조작cursor
    with conn.cursor() as cur : 
        # cur.executemany( SQL , [ (값,값),(값,값)] ) # execute( SQL, ( 값 ) )
        cur.executemany( "insert into rag_chunks(chunk_no,content,embedding)values( %s, %s, %s )",
                        [ (i+1, chunks[i] , vectors[i]) for i in range( len(chunks ))] )
    conn.commit() # SQL 실행 완료 
    # 5. 벡터 DB 연결 종료 
    conn.close()
    return { "저장건수" : len(chunks) }

#4) 파이프라인 만들기
# 프롬프트 -> LLM -> 파싱 
# 설치: pip install langchain_core
# 1) 프롬프트 : 시스템 과 질문 구분 하는 템플릿 지원 
from langchain_core.prompts import ChatPromptTemplate
# ChatPromptTemplate.from_messages([('system','AI해야할것'),('human','질문')])
rag_prompt =ChatPromptTemplate.from_messages([
    ("system","아래 [참고 문서] 만을 근거로 사용자의 [질문] 에 정확하게 답변한다.참고 문서에 없는 내용은 추측하지 말고 '제공된 문서에서 관련 정보를 찾을 수 없습니다'라고 답변한다.[참고 문서] {content_text}"),
    ("human","{contents}")
])
# 2) 체인 순서 정하기 , 프롬프트 -> LLM -> 파싱(StrOutputParser)
from langchain_core.output_parsers import StrOutputParser 
lang_chain = rag_prompt | LLM | StrOutputParser()
# 4) 
def rag_chain( contents ):
    results = search_chunks( contents ) # 1. 질문에 따른 유사도한 청크 찾기
    content_text = "" # 2.여러개 청크 들을 한문장(하나의 프롬프트) 으로 만들기
    for r in results :
        content_text += f'-[청크 {r['청크번호']} 유사도:{r['유사도']} 원문:{r['원문']} ] \n'
    # 3. 3-3) 4 와 다르게 체인 사용
    answer = lang_chain.invoke( { 'content_text' : content_text , 'contents': contents } )
    # 4. 결과
    return {'질문' : contents , '답변':answer , '참고문서' : results }

#5) 랭그래프에서 사용할 도구 만들기 
from langchain_core.tools import tool # 랭그래프(에이전트) 에서 제공 하는 기능/도구
# 5-1) 도구1 # LLM이 사용 가능 하도록 다양한 함수/기능 제공 / MCP( 다른 서버 연결 )
@tool 
def search_rag( contents:str ) :
    # 중요!!! , """ LLM 이 해당 tool(도구) 사용 해야하는 판단 근거 설명"""
    """사내 규정, 사내 보안 수칙, 교환 및 반품 정책, 배송 안내 등 내부 문서를 검색할 때 사용합니다."""
    results = search_chunks( contents ) # 1. LLM 참고할 유사한 청크 찾기 
    content_text = ""# 2. 청크자료 정리 - 유사도,원문,출처 포함하면 좋다. 
    for r in results :
        if r['유사도'] >= 0.35 : # 유사도가 35% 이상이면 사용 
            content_text += f'-[청크 {r['청크번호']} 유사도:{r['유사도']} 원문:{r['원문']} ] \n'
    if content_text == "" :
        return "제공된 문서에서 관련 정보를 찾을 수 없습니다"
    return content_text 

@tool
def shipping_fee( order_amount:int , island:bool  ) :
    """주문 금액(order_amount)과 제주/도서산간 여부(island)를 받아 최종 배송비 계산할 때 사용합니다."""
    base_fee = 0 if order_amount >= 50000 else 3000
    extra_fee = 3000 if island else 0 
    return f'총 배송비 { base_fee + extra_fee }원(추가비용:{extra_fee}원 )'

##### 여러가지 #tool(함수) 만들어서 LLM이 해당 tool 사용해야 할 이유/근거 명시
tools = [ search_rag , shipping_fee ] # 리스트에 여러개 tool 함수 담아준다.
LLM_WITH_TOOLS = LLM.bind_tools( tools ) # LLM 사용 가능 하도록 tools(리스트) 전달한다. 

# 5-2) 랭그래프 구성
# (1) 상태 준비 : 현재 대화 상태(state/여러 툴 상태공유) 받아 LLM 다음 행동 결정하는 노드
from langchain_core.messages import SystemMessage
def agent_node( state ) :  # 에이전트가 도구 활용 지침을 시스템 메시지 담기
    sys_msg = SystemMessage( content = """사내 규정 및 고객 응대 AI에이전트 입니다. 
    질문에 답하기 위해 필요한 도구(search_rag, shipping_fee )를 적극 활용하고,
    문서 검색 결과가 없으면 추측하지 말고 찾을 수 없다고 답변하세요.""")
    response = LLM_WITH_TOOLS.invoke( [sys_msg] + state['messages'] ) # 시스템 메시지와 누적된 대화내역 함께 전달 
    return { "messages" : [response] } # LLM 응답 메시지를 messages 리스트에 추가한다. 

# (2) 상태 (그래프) 배치, 설치: pip install langgraph
from langgraph.graph import StateGraph, MessagesState
workflow = StateGraph( MessagesState ) # 메시지 상태 구조를 사용하는 랭그래프 워크플로우 객체 생성 
workflow.add_node( 'agent' , agent_node ) # 'agent' 라는 이름으로 LLM 판단 하고 상태 그래프 등록

# (3) 툴 흐름 연결 
from langgraph.prebuilt import ToolNode , tools_condition
workflow.add_node( 'tools' , ToolNode( tools ) ) # ToolNode( 내가만든 툴리스트 )

from langgraph.graph import START 
workflow.add_edge( START, 'agent') # 랭그래프가 시작하면 연결한 노드 명 
workflow.add_conditional_edges('agent',  tools_condition ) # 'agent' 노드가 실행 이후 분기 판단
workflow.add_edge( 'tools' , 'agent' ) # 'tools 노드가 실행 이후 'agent' 순환 연결 
# (4) 최종 플로우 조립 
agent_graph = workflow.compile() # 정의된 노드/엣지 가 등록된 플로우 컴파일

# 5-3) 랭그래프 서비스 실행 
from langchain_core.messages import HumanMessage
def rag_agent( contents ) :
    # 5-2) 에서 정의한 그래프 플로우 가지고 LLM 시작 
    # agent_graph.invoke( {"messages" : [HumanMessage(content= 사용자의프롬프트 )] } )
    result = agent_graph.invoke( 
        {"messages" : [HumanMessage(content= contents )] }, # 사용자 질문/프롬프트 최소 실행
        config={"recursion_limit" : 10 } # 에이전트가 툴 사용하는 반복 수 제한 5 ~ 10
    )
    # 에이전트 여러번 실행 가능 하므로 [-1] 마지막의 답변만 반환 
    answer = result['messages'][-1].content
    if isinstance( answer , list ) : # 해당 하는 답변이 리스트 타입 이면  
        answer = answer[0]['text']  # 첫번째 요소의 답변 꺼내기 
    return answer 
# 실행확인 : 도커에서 PGVECTOR 실행
# 주의할점 : (1) tool 메소드에서 타입 꼭 명시 , 변수명:타입명  (2) 루프제한 config={"recursion_limit" : 제한수 }

# 6) 채팅 상태 기억하는 에이전트
# 설치: pip install langgraph-checkpoint-postgres "psycopg[binary]"
# 6-1) 데이터베이스 연결 , DB_CONFIG : 0-2에서 설정한 db연동값 
# 트랜잭션 : 여러개의 INSERT/UPDATE/DELETE 하나의 논리로 묶어서 
#           하나라도 실패하면 ROLLBACK 모두 성공하면 COMMIT 
from psycopg import Connection
from psycopg.rows import dict_row # 조회/저장 상태 딕셔너리로 (DB 레코드<-->딕셔너리) 직렬화 
pg_conn = Connection.connect( **DB_CONFIG , autocommit=True , row_factory = dict_row  )

# 6-2) 랭그래프 대화 상태를 연동한 DB에 저장하고 체크포인트 불러오기 
from langgraph.checkpoint.postgres import PostgresSaver
memory = PostgresSaver( pg_conn )
memory.setup() # 최초 실행시 기록 저장을 위한 체크포인트 테이블 자동 생성 
# checkpoints: 랭그래프내 각 단계의 스냅샷(상태저장)
# checkpoint_blobs: 메세지들을 직렬화 하여 바이트로 저장 
# checkpoint_writes: 노드가 실행되는 동안 발생하는 중간 쓰기 저장
# checkpoint_migrations: 변경 이력을 관리
chat_agent_graph = workflow.compile( checkpointer = memory ) # 현재 사용중인 랭그래프 워크플로우 
# 6-3) 대화 기록 
def rag_pointer( contents , thread_id:str ) : 
    result = chat_agent_graph.invoke( 
        {'messages' : [HumanMessage(content=contents )] } , # 사용자의 질문 
        # thread_id : 대화 기록에 세션 구분식별자, 주로 회원pk 또는 채팅방번호
        config={ 'configurable' : {'thread_id' : thread_id } ,  
                'recursion_limit' : 10  }
    )
    answer = result['messages'][-1].content
    if isinstance( answer , list ) :
        answer = answer[0]['text']  
    return {  '세션ID' : thread_id , '질문' : contents , '답변' : answer }

# 6-4) 대화 기록 삭제 
def delete_pointer( thread_id:str ) : 
    # 대화 메모리에서 특정한 스레드/세션 삭제 
    # memory.delete_thread( 삭제할스레드값 )
    memory.delete_thread( thread_id )
    return { '상태' , '삭제완료' }

# 6-5 ) 세션/스레드 별 대화 내역 전체 조회 * 채팅 화면이 초기화 되는 경우 최초 1번 실행*
def history_pointer( thread_id:str ) :
    config = { "configurable" : {'thread_id' : thread_id} }
    # .get_state( "configurable" : {'thread_id' : 조회할세션} )
    state = chat_agent_graph.get_state( config )
    # type:human 사람 , type:ai 답변 
    # 1) 대화내역이 없으면 
    if not state.values or 'messages' not in state.values : 
        return {'총메시지수' : 0 , '대화목록' : [ ] }
    # 2) 대화내역이 있으면 human 과 ai 구분 
    history = [ ]
    for msg in state.values['messages'] : 
        if msg.type == 'human' : # 메시지 타입이 human 이면 
            history.append( { '역할' : 'user' , '내용' : msg.content} )
        elif msg.type =='ai' :  # 메시지 타입이 ai 이면 
            text = msg.content[0]['text'] if isinstance( msg.content , list ) else msg.content 
            history.append( { '역할' : 'assistant' , '내용' : text } )
    return { '총메시지수' : len(history)  , '대화목록' : history }