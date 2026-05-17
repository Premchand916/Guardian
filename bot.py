import os
from dotenv import load_dotenv
from slack_sdk import WebClient

load_dotenv()

client = WebClient(token=os.getenv("SLACK_BOT_TOKEN"))

response = client.chat_postMessage(
    channel=os.getenv("SLACK_APPROVAL_CHANNEL"),
    text="Hello from Slack Bot 🚀"
)

print(response)