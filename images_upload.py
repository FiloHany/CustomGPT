import base64

# Function to encode a local image file to base64
def encode_image(image_path):
    """
    Encode a local image file to base64 string.
    
    Args:
        image_path (str): Path to the local image file
    
    Returns:
        str: Base64 encoded image string
    """
    try:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode('utf-8')
    except FileNotFoundError:
        print(f"Error: Image file not found at {image_path}")
        return None
    except Exception as e:
        print(f"Error encoding image: {str(e)}")
        return None

def check_image(image_url: str) -> list:
    """
    Process image URL/path and return formatted content for OpenAI API.
    
    Args:
        image_url (str): URL or local path to image
    
    Returns:
        list: List containing image content formatted for OpenAI API
    """
    if not image_url:
        return []
    
    user_contents = []
    
    try:
        if image_url.startswith('http'):
            # External URL - use directly
            image_url = image_url
        else:
            # Local file - encode to base64
            base64_image = encode_image(image_url)
            if base64_image is None:
                return []
            
            # Determine image format based on file extension
            if image_url.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp')):
                if image_url.lower().endswith('.png'):
                    image_format = 'png'
                elif image_url.lower().endswith(('.jpg', '.jpeg')):
                    image_format = 'jpeg'
                elif image_url.lower().endswith('.gif'):
                    image_format = 'gif'
                elif image_url.lower().endswith('.bmp'):
                    image_format = 'bmp'
                else:
                    image_format = 'png'  # default
            else:
                image_format = 'png'  # default
            
            image_url = f"data:image/{image_format};base64,{base64_image}"
        
        user_contents.append({
            "type": "image_url",
            "image_url": {
                "url": image_url,
                "detail": "high"  # OpenAI supports "low", "high", "auto"
            }
        })
        
        return user_contents
    
    except Exception as e:
        print(f"Error processing image: {str(e)}")
        return []

# Alternative function for multiple images
def check_multiple_images(image_urls: list) -> list:
    """
    Process multiple image URLs/paths and return formatted content for OpenAI API.
    
    Args:
        image_urls (list): List of URLs or local paths to images
    
    Returns:
        list: List containing all image contents formatted for OpenAI API
    """
    all_contents = []
    for image_url in image_urls:
        contents = check_image(image_url)
        all_contents.extend(contents)
    return all_contents