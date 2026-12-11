"""Process-local admission control for heavyweight local model calls."""
import threading


# AMC's local extractor and reranker share one heavyweight Ollama model. Keep
# their combined in-flight model work to one request per API process.
LOCAL_MODEL_SLOT = threading.BoundedSemaphore(1)
