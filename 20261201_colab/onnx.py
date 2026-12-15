# 코랩에서 학습한 YOLO(best.onnx)로 사진 속 헬멧 수를 반환하는 FASTAPI 서버
# 1) 의존성 설치: py -3.12 -m pip install fastapi uvicorn python-multipart onnxruntime pillow numpy
# 2) best.onnx 를 이 파일(onnx.py)과 같은 폴더에 둔다
# 3) 실행 후 http://127.0.0.1:8000/docs 에서 테스트
# 4) 외부 공유: cmd 에서 cloudflared tunnel --url http://localhost:8000
import io
import os

import numpy as np
import onnxruntime as ort
import uvicorn
from fastapi import FastAPI, UploadFile
from PIL import Image, ImageOps

# onnx.py 가 있는 폴더 (터미널 위치와 상관없이 best.onnx 를 찾기 위함)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SIZE = 640        # 모델 입력 크기
CONF = 0.5        # 신뢰도 기준
HELMET_ID = 0     # 0: helmet (모델 클래스 번호)

app = FastAPI()

# (서버 실행 시 1번) ONNX 파일 가져오기
session = ort.InferenceSession(os.path.join(BASE_DIR, "best.onnx"))
model_name = session.get_inputs()[0].name  # ONNX 런타임 입력 텐서 이름 추출


@app.post("/onnx")  # 자바: 타입 변수명 , # 파이썬 변수명: 타입명
async def onnx(file: UploadFile):  # UploadFile 타입의 객체로 비동기
    # 1) 업로드된 이미지 바이트로 가져오기
    image_bytes = await file.read()
    img = Image.open(io.BytesIO(image_bytes)).convert('RGB')

    # 2) 비율 유지 + 회색 여백(letterbox) → 640x640 (코랩 YOLO 전처리와 동일)
    w0, h0 = img.size                                         # 원본 크기
    r = min(SIZE / w0, SIZE / h0)                             # 축소 비율
    pad_x, pad_y = (SIZE - w0 * r) / 2, (SIZE - h0 * r) / 2   # 좌우 / 상하 여백
    img = ImageOps.pad(img, (SIZE, SIZE), color=(114, 114, 114))

    # 3) 텐서 형식으로 변경 = (1, 3, 640, 640)
    img = np.array(img, dtype=np.float32) / 255.0  # 이미지 ( H, W, C ) # 0 ~ 255 -> 0 ~ 1
    img = np.transpose(img, (2, 0, 1))             # 이미지 ( C, H, W )
    tensor = np.expand_dims(img, axis=0)           # 이미지 ( N, C, H, W ) # (배치, 채널, 높이, 가로)

    # 4) ONNX 추론 → (300, 6) = (x1, y1, x2, y2, 신뢰도, 클래스)
    preds = session.run(None, {model_name: tensor})[0][0]

    detections = []
    for row in preds:
        score = float(row[4])   # 탐지 신뢰도 점수
        class_id = int(row[5])  # 탐지 클래스 번호 (0: helmet)
        if score >= CONF and class_id == HELMET_ID:
            # 640 캔버스 좌표 → 원본 사진 좌표로 되돌리기
            x1 = int((row[0] - pad_x) / r)  # 좌측 상단 X
            y1 = int((row[1] - pad_y) / r)  # 좌측 상단 Y
            x2 = int((row[2] - pad_x) / r)  # 우측 하단 X
            y2 = int((row[3] - pad_y) / r)  # 우측 하단 Y
            detections.append({
                '신뢰도': round(score, 4),
                '좌표': [x1, y1, x2, y2],
            })

    # 5) 반환
    return {
        '탐지개수': len(detections),
        '탐지목록': detections,
    }


# 서버 실행 (반드시 파일 맨 아래)
if __name__ == "__main__":
    uvicorn.run('onnx:app', host="127.0.0.1", port=8000, reload=True, app_dir=BASE_DIR)