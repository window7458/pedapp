#!/bin/bash
# 1) Qwen3.5-9B 를 vLLM 으로 띄우고 (뒤에서, 올리기에 몇 분)  2) SJ server.py 를 바로 연다.
#    server.py 는 곧바로 응답하고, /api/health 의 "vlm" 이 true 가 되면 묘사를 할 수 있다 (앱이 미리 깨움).
# 모델 파일은 저장 버킷(/data/models/...)에서 읽는다 — Cloud Run 의 디스크는 메모리라 17.6 GB 를 받아 두면 메모리가 모자란다.
# MODEL_PATH 가 없으면 Hugging Face 에서 받는다(PC · 시험용). 이름은 SJ server.py 가 부르는 VLM_MODEL 로 맞춘다.
#
# 11/29 고침 — "풍경 서버 준비 중" 이 끝나지 않던 것:
#   · L4(24 GB)에서 모델이 17.6 GB 를 차지해, 비율 0.90 이면 KV 캐시가 0.32 GB 만 남는다 → 길이 8192 에 필요한 0.35 GB 가 모자라
#     vLLM 이 매번 꺼졌다(11/29 하루 6번). Whisper 는 CPU 라 GPU 엔 vLLM 하나뿐 → 비율 0.95, 동시 요청 4.
#   · 더 넉넉하게: 먼저 FP8 로 올린다(무게 절반 → KV 캐시 약 9 GB). FP8 이 안 되면 bf16(0.95) → 길이 4096 순서로. VLM_FP8=0 이면 bf16 부터.
#   · runai streamer 는 빠르지 않았다(326초 vs 기본 296초). 실패하면 처음부터 다시 읽어 시간만 두 배 → 기본은 안 씀(STREAMER=1 로 켬).
#   · 그래도 실패하면 길이를 4096 으로 줄여 한 번 더. 그마저 실패하면 컨테이너를 끝내서 Cloud Run 이 새로 띄우게 한다
#     (살아만 있고 묘사를 못 하는 서버가 GPU 를 잡고 "준비 중" 만 말하지 않도록).
MODEL="${MODEL_PATH:-${VLM_MODEL:-Qwen/Qwen3.5-9B}}"
serve() {
  vllm serve "$MODEL" --served-model-name "${VLM_MODEL:-Qwen/Qwen3.5-9B}" \
    --host 127.0.0.1 --port 8000 --max-model-len "${VLM_MAX_LEN:-8192}" \
    --gpu-memory-utilization "${VLM_GPU_UTIL:-0.95}" --enforce-eager --max-num-seqs 4 --max-num-batched-tokens 4096 \
    --limit-mm-per-prompt '{"image":1,"video":0}' "$@"
}
MAIN=$$
(
  T0=$(date +%s)
  ( for i in $(seq 1 900); do
      curl -sf http://127.0.0.1:8000/v1/models >/dev/null 2>&1 && { echo "[start] vLLM 준비 $(( $(date +%s) - T0 ))초"; exit 0; }
      sleep 2
    done ) &
  if [ "${STREAMER:-0}" != "0" ] && python3 -c "import runai_model_streamer" 2>/dev/null; then
    echo "[start] 모델 읽기: runai_streamer (동시 ${STREAMER_CONCURRENCY:-16})"
    serve --load-format runai_streamer \
      --model-loader-extra-config "{\"concurrency\":${STREAMER_CONCURRENCY:-16},\"memory_limit\":${STREAMER_MEM:-4294967296}}"
  elif [ "${VLM_FP8:-1}" != "0" ]; then
    # FP8: 읽으면서 무게를 8비트로 줄여 GPU 에 올린다 (L4 는 FP8 지원). 17.6 GB → 약 10 GB, KV 캐시가 약 9 GB 로 넉넉해진다
    echo "[start] 모델 읽기: 기본 방식 + FP8"
    serve --quantization fp8 --gpu-memory-utilization "${VLM_GPU_UTIL_FP8:-0.92}"
    echo "[start] FP8 로 꺼짐 → bf16 으로 다시 ($(( $(date +%s) - T0 ))초)"
    serve
  else
    echo "[start] 모델 읽기: 기본 방식"
    serve
  fi
  echo "[start] vLLM 꺼짐 → 길이 4096 으로 한 번 더 ($(( $(date +%s) - T0 ))초)"
  serve --max-model-len 4096
  echo "[start] vLLM 다시 실패 → 컨테이너를 끝냄 (Cloud Run 이 새로 띄움)"
  kill "$MAIN"
) &
exec python3 -m uvicorn server:app --host 0.0.0.0 --port "${PORT:-8080}"
