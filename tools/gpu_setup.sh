#!/usr/bin/env bash
# Once per GPU runtime (Colab deletes everything when the runtime ends). Started by `brownout gpu setup`
# in the pushed repo folder on the box; edit freely, it is just a script.
#
#   brownout gpu setup          # Cloud-OpsBench + Brownout's light packages; enough for tests, check_template
#   brownout gpu setup verl     # also verl + SGLang, for train/verl_bridge/pilot.sh (minutes; see below)
#
# Writes .gpu_env, which every `brownout gpu run` job sources first.
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$PWD
WORK=$(dirname "$REPO")                                   # /content on Colab
OPSBENCH=${CLOUDOPSBENCH_ROOT:-$WORK/cloudopsbench}

echo "== GPU"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader || echo "no nvidia-smi"

echo "== Cloud-OpsBench -> $OPSBENCH"
# same source as train/verl_bridge/modal_app.py
[ -d "$OPSBENCH/.git" ] || git clone --depth 1 https://github.com/LLM4Ops/Cloud-OpsBench "$OPSBENCH"

echo "== packages"
# requirements.txt minus daytona (sandboxes are not used on the GPU box). Colab already has torch/transformers.
python3 -m pip install -q "pydantic>=2" openai

if [ "${1:-}" = verl ]; then
  echo "== verl (same pins as modal_app.py)"
  # Modal used verl's prebuilt image (verlai/verl:sgl0512.dev4). Here SGLang is pip-installed over the
  # runtime's torch instead. NOT verified on Colab: if this step fails, read the error before retrying.
  python3 -m pip install "sglang[all]==0.5.12"
  python3 -m pip install --no-deps git+https://github.com/volcengine/verl.git@v0.9.1
  python3 -m pip install --no-deps git+https://github.com/Ascend/TransferQueue.git@v0.1.11
  python3 -c "import verl, sglang; print('verl', verl.__version__, 'sglang', sglang.__version__)"
fi

cat > "$REPO/.gpu_env" <<EOF
export CLOUDOPSBENCH_ROOT=$OPSBENCH
export HF_HOME=\${HF_HOME:-$WORK/hf}
export NGPUS=\${NGPUS:-1}                  # pilot.sh defaults to 4 GPUs; one rented A100 is 1
export WANDB_MODE=\${WANDB_MODE:-offline}  # no W&B key on the box unless you put one there
export NCCL_NVLS_ENABLE=0
EOF
echo "== wrote $REPO/.gpu_env"
python3 -V
python3 -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())" || true
