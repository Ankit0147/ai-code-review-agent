FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY examples ./examples
COPY tests ./tests
RUN pip install --no-cache-dir .

# Memory DB lives in /tmp inside the container; mount a volume there to persist.
ENV AI_CODE_REVIEW_DB=/tmp/review_memory.sqlite3
USER nobody
# Demo reviews the labelled SAMPLE diff; it approves/merges nothing.
# Run the tests instead with:
#   docker run --rm <image> python -m unittest discover -s tests -v
CMD ["ai-code-review-agent", "demo"]
