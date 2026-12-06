from dotenv import load_dotenv, find_dotenv
import os

env_file = find_dotenv()

print("Found .env:", env_file)

load_dotenv(env_file, override=True)

print("Credential Path:", os.getenv("GOOGLE_APPLICATION_CREDENTIALS"))