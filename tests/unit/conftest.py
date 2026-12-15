import os

# Fake, local-only settings so imports never need real AWS credentials.
os.environ.setdefault("AWS_DEFAULT_REGION", "af-south-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
