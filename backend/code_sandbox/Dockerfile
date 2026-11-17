# Code Improvement Studio sandbox image.
#
# Untrusted uploaded code and AI-generated code run ONLY inside this image, started by
# app/agents/tools/sandbox/docker_sandbox.py with: no network, read-only root filesystem,
# a size-limited /tmp, all capabilities dropped, no-new-privileges, non-root user,
# and CPU / memory / PID limits. Nothing is installed at run time.
#
# Build (from backend/):  docker build -t ada-code-sandbox:1.0 code_sandbox
FROM node:22.11.0-bookworm-slim AS node

FROM python:3.12.7-slim-bookworm

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && node --version && npm --version

# Fixed allowlist of Python libraries available to user code (no runtime installs).
RUN pip install --no-cache-dir \
      "numpy==1.26.4" "pandas==2.2.3" "scipy==1.14.1" "statsmodels==0.14.4" \
      "scikit-learn==1.5.2" "matplotlib==3.9.2" "seaborn==0.13.2" "openpyxl==3.1.5" \
      "requests==2.32.3" "pytest==8.3.3"

WORKDIR /opt/sandbox
COPY package.json ./
# Tools only (tsc, eslint, pyright). --ignore-scripts: no package lifecycle scripts run.
RUN npm install --omit=dev --ignore-scripts --no-audit --no-fund \
 && ./node_modules/.bin/tsc --version && ./node_modules/.bin/eslint --version \
 && ./node_modules/.bin/pyright --version
COPY runner.py measure.py ./
RUN chmod -R a+rX /opt/sandbox

ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
ENTRYPOINT ["python", "/opt/sandbox/runner.py"]
