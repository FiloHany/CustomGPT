#!/usr/bin/env python3
# src/Custom/CustomGPT_OpenAI.py
"""
This module defines a function to interact with OpenAI's GPT models directly via the OpenAI API.
It supports both text and image inputs, along with system and user roles.
"""
from openai import OpenAI
import os
from dotenv import load_dotenv

from system_prompt import System_prompt_2
from images_upload import check_image

# Load environment variables from .env file
load_dotenv()

# Initialize the OpenAI client with the official OpenAI API
client = OpenAI(
    api_key=os.getenv("OPENAI_API_KEY")
)

# Function to call OpenAI's GPT model with scalable text and image input and also system and user roles and return the response
def get_gpt_response(UserPrompt: str, ImageURL: str = None, model: str = "gpt-4o-mini", store: bool = False) -> str:
    """
    Get response from OpenAI's GPT model with optional image input.
    
    Args:
        UserPrompt (str): The user's text prompt
        ImageURL (str, optional): Path to local image or URL to image
        model (str): OpenAI model to use (default: "gpt-4o-mini")
        store (bool): Whether to store the conversation (default: False)
    
    Returns:
        str: The model's response
    """
    SystemPrompt = System_prompt_2
    messages = [
        {
            "role": "system",
            "content": SystemPrompt
        }
    ]
    
    user_content = [
        {
            "type": "text",
            "text": UserPrompt
        }
    ]
    
    # Add image if provided
    if ImageURL:
        image_content = check_image(ImageURL)
        if image_content:
            user_content.extend(image_content)
    
    messages.append({
        "role": "user",
        "content": user_content
    })
    
    # Create completion with OpenAI API
    completion = client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=2000,
        store=store  # Store conversation if requested
    )
    
    return completion.choices[0].message.content

# Alternative function using the responses API format you mentioned
def get_gpt_response_alt(UserPrompt: str, model: str = "gpt-4o-mini", store: bool = True) -> str:
    """
    Alternative function using a responses-like API format.
    Note: This mimics the format you mentioned but uses standard chat completions.
    """
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system", 
                    "content": System_prompt_2
                },
                {
                    "role": "user",
                    "content": UserPrompt
                }
            ],
            store=store,
            max_tokens=1000
        )
        return response.choices[0].message.content
    except Exception as e:
        return f"Error: {str(e)}"

# Example usage
if __name__ == "__main__":
    response = get_gpt_response(
        "give me a trade to enter in only one line",
        ImageURL=
       r"F:/Final_Trading_Full_Strategy/ai_trading_bot/src/Custom/images/trade3.png"
    )
    print("GPT Response:")
    print(response)
    
    # Interactive mode (commented out)
    # while True:
    #     user_input = input("Enter your prompt (or 'exit' to quit): ")
    #     if user_input.lower() == 'exit':
    #         break
    #     image_path = input("Enter image path (or leave blank for no image): ")
    #     image_path = image_path if image_path else None
    #     response = get_gpt_response(user_input, image_path)
    #     print("GPT Response:\n", response)