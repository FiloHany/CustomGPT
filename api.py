#!/usr/bin/env python3
# src/Custom/api_openai.py
"""
Production-Ready FastAPI server for Gold Trading Assistant using OpenAI API
Professional-grade trading recommendations with enhanced security and monitoring
"""

from fastapi import FastAPI, HTTPException, File, UploadFile, Form, Depends, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
import base64
import os
import logging
import time
from datetime import datetime
import hashlib
import hmac
from contextlib import asynccontextmanager
from PIL import Image
from dotenv import load_dotenv
from openai import OpenAI
import uvicorn
import numpy as np

from system_prompt import System_prompt_2

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('trading_api.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Security
security = HTTPBearer(auto_error=False)
API_SECRET_KEY = os.getenv("API_SECRET_KEY", "your-secret-key-change-in-production")

# System prompt for gold trading
GOLD_TRADING_SYSTEM_PROMPT = System_prompt_2
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown events"""
    logger.info("Starting Gold Trading API with OpenAI...")
    
    # Initialize OpenAI client
    try:
        global client
        client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY")
        )
        
        # Test connection
        test_response = client.chat.completions.create(
            model=os.getenv("MODEL_NAME", "gpt-4o-mini"),
            messages=[{"role": "user", "content": "test"}],
            max_tokens=5
        )
        logger.info("OpenAI client initialized successfully")
        
    except Exception as e:
        logger.error(f"Failed to initialize OpenAI client: {e}")
        raise
    
    yield
    
    logger.info("Shutting down Gold Trading API...")

# Initialize FastAPI app
app = FastAPI(
    title="Gold Trading Assistant API",
    description="Professional-grade API for gold trading analysis and recommendations using OpenAI",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs" if os.getenv("ENVIRONMENT") != "production" else None,
    redoc_url="/redoc" if os.getenv("ENVIRONMENT") != "production" else None
)

# Security Middleware
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["*"])  # Configure for production

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOWED_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# Rate limiting storage (in production use Redis)
rate_limit_storage = {}

# Pydantic models
class BaseRequest(BaseModel):
    max_tokens: Optional[int] = Field(default=1500, ge=100, le=4000)
    model: Optional[str] = Field(default="gpt-4o-mini")
    store: Optional[bool] = Field(default=False)
    
    @field_validator('max_tokens')
    def validate_max_tokens(cls, v):
        return min(v, 4000)  # Cap at 4000 tokens

class TextAnalysisRequest(BaseRequest):
    prompt: str = Field(..., min_length=5, max_length=2000)
    analysis_type: Optional[str] = Field(default="general", pattern="^(general|technical|news|risk|pattern)$")

class ChartAnalysisRequest(BaseRequest):
    prompt: str = Field(..., min_length=5, max_length=2000)
    image_url: Optional[str] = Field(default=None)

class NewsAnalysisRequest(BaseRequest):
    news_headline: str = Field(..., min_length=10, max_length=500)
    market_context: Optional[str] = Field(default=None, max_length=1000)

class TradingResponse(BaseModel):
    success: bool
    response: str
    analysis_type: str
    timestamp: str
    confidence_score: Optional[int] = Field(default=None, ge=0, le=100)
    trade_ideas: Optional[List[dict]] = None
    error: Optional[str] = None

class HealthResponse(BaseModel):
    status: str
    timestamp: str
    api_connection: str
    uptime: Optional[str] = None

# Security functions
def verify_api_key(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Verify API key for production use"""
    if os.getenv("ENVIRONMENT") == "production":
        if not credentials or credentials.credentials != API_SECRET_KEY:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key"
            )
    return True

def check_rate_limit(client_ip: str) -> bool:
    """Simple rate limiting (use Redis in production)"""
    current_time = time.time()
    if client_ip not in rate_limit_storage:
        rate_limit_storage[client_ip] = []
    
    # Remove old requests (older than 1 hour)
    rate_limit_storage[client_ip] = [
        timestamp for timestamp in rate_limit_storage[client_ip]
        if current_time - timestamp < 3600
    ]
    
    # Check if under limit (100 requests per hour)
    if len(rate_limit_storage[client_ip]) >= 100:
        return False
    
    rate_limit_storage[client_ip].append(current_time)
    return True

# Helper function to encode image
def encode_image_to_base64(image_data: bytes, content_type: str) -> str:
    """Encode image data to base64 URL format"""
    base64_image = base64.b64encode(image_data).decode('utf-8')
    return f"data:{content_type};base64,{base64_image}"

# Core functions
def get_gold_trading_analysis(prompt: str, image_url: str = None, max_tokens: int = 1500, model: str = "gpt-4o-mini", store: bool = False) -> dict:
    """Enhanced trading analysis with structured output using OpenAI"""
    try:
        messages = [
            {
                "role": "system",
                "content": GOLD_TRADING_SYSTEM_PROMPT
            }
        ]
        
        user_content = [
            {
                "type": "text",
                "text": f"Analyze the following for gold trading opportunities: {prompt}"
            }
        ]
        
        if image_url:
            user_content.append({
                "type": "image_url",
                "image_url": {
                    "url": image_url,
                    "detail": "auto"
                }
            })
        
        messages.append({
            "role": "user",
            "content": user_content
        })
        
        completion = client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            messages=messages,
            temperature=0.3,  # Lower temperature for more consistent trading analysis
            store=store
        )
        
        response_text = completion.choices[0].message.content
        
        # Extract confidence score and trade ideas (basic parsing)
        confidence_score = extract_confidence_score(response_text)
        trade_ideas = extract_trade_ideas(response_text)
        
        return {
            "response": response_text,
            "confidence_score": confidence_score,
            "trade_ideas": trade_ideas
        }
        
    except Exception as e:
        logger.error(f"OpenAI API error: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Analysis service error: {str(e)}"
        )

def extract_confidence_score(text: str) -> Optional[int]:
    """Extract confidence score from response text"""
    import re
    confidence_match = re.search(r'[Cc]onfidence[:\s]+(\d+)', text)
    if confidence_match:
        return int(confidence_match.group(1))
    
    # Look for High/Med/Low confidence
    if 'High' in text and 'onfidence' in text:
        return 85
    elif 'Med' in text and 'onfidence' in text:
        return 65
    elif 'Low' in text and 'onfidence' in text:
        return 35
    
    return None

def extract_trade_ideas(text: str) -> List[dict]:
    """Extract structured trade ideas from response"""
    trade_ideas = []
    
    # Basic pattern matching for trade setups
    import re
    
    # Look for entry/stop/target patterns
    trade_patterns = re.finditer(
        r'(Long|Short|Buy|Sell)\s+.*?(?:Entry[:\s]+([0-9.]+))?.*?(?:Stop[:\s]+([0-9.]+))?.*?(?:Target[:\s]+([0-9.]+))?',
        text,
        re.IGNORECASE | re.DOTALL
    )
    
    for match in trade_patterns:
        direction = match.group(1).upper()
        entry = match.group(2)
        stop = match.group(3)
        target = match.group(4)
        
        if entry and stop and target:
            try:
                trade_idea = {
                    "direction": "LONG" if direction in ["LONG", "BUY"] else "SHORT",
                    "entry": float(entry),
                    "stop": float(stop),
                    "target": float(target),
                    "risk_reward": round(abs(float(target) - float(entry)) / abs(float(entry) - float(stop)), 2)
                }
                trade_ideas.append(trade_idea)
            except (ValueError, ZeroDivisionError):
                continue
    
    return trade_ideas

# API Endpoints
@app.get("/", response_model=dict)
async def root():
    """API information endpoint"""
    return {
        "service": "Gold Trading Assistant API",
        "version": "2.0.0",
        "powered_by": "OpenAI",
        "status": "operational",
        "documentation": "/docs" if os.getenv("ENVIRONMENT") != "production" else "Contact admin for docs"
    }

@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Enhanced health check with OpenAI API connectivity test"""
    try:
        start_time = time.time()
        
        # Test OpenAI connection
        test_response = client.chat.completions.create(
            model=os.getenv("MODEL_NAME", "gpt-4o-mini"),
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=5
        )
        
        api_latency = round((time.time() - start_time) * 1000, 2)
        
        return HealthResponse(
            status="healthy",
            timestamp=datetime.utcnow().isoformat(),
            api_connection=f"ok ({api_latency}ms)",
            uptime=f"{time.time() - app.state.start_time:.0f}s" if hasattr(app.state, 'start_time') else None
        )
        
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return HealthResponse(
            status="unhealthy",
            timestamp=datetime.utcnow().isoformat(),
            api_connection=f"error: {str(e)}"
        )

@app.post("/trading/text-analysis", response_model=TradingResponse)
async def text_analysis(
    request: TextAnalysisRequest,
    authenticated: bool = Depends(verify_api_key)
):
    """Professional gold trading text analysis"""
    try:
        logger.info(f"Text analysis request: {request.analysis_type}")
        
        # Enhance prompt based on analysis type
        enhanced_prompt = enhance_prompt_by_type(request.prompt, request.analysis_type)
        
        result = get_gold_trading_analysis(
            prompt=enhanced_prompt,
            max_tokens=request.max_tokens,
            model=request.model,
            store=request.store
        )
        
        return TradingResponse(
            success=True,
            response=result["response"],
            analysis_type=request.analysis_type,
            timestamp=datetime.utcnow().isoformat(),
            confidence_score=result["confidence_score"],
            trade_ideas=result["trade_ideas"]
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Text analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/trading/chart-analysis", response_model=TradingResponse)
async def chart_analysis(
    request: ChartAnalysisRequest,
    authenticated: bool = Depends(verify_api_key)
):
    """Professional gold chart pattern analysis"""
    try:
        logger.info("Chart analysis request with image URL")
        
        result = get_gold_trading_analysis(
            prompt=request.prompt,
            image_url=request.image_url,
            max_tokens=request.max_tokens,
            model=request.model,
            store=request.store
        )
        
        return TradingResponse(
            success=True,
            response=result["response"],
            analysis_type="chart",
            timestamp=datetime.utcnow().isoformat(),
            confidence_score=result["confidence_score"],
            trade_ideas=result["trade_ideas"]
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Chart analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/trading/chart-upload", response_model=TradingResponse)
async def chart_upload_analysis(
    prompt: str = Form(..., min_length=5),
    max_tokens: int = Form(default=1500, ge=100, le=4000),
    model: str = Form(default="gpt-4o-mini"),
    store: bool = Form(default=False),
    image: UploadFile = File(...),
    authenticated: bool = Depends(verify_api_key)
):
    """Chart analysis with file upload"""
    try:
        # Validate image
        if not image.content_type.startswith('image/'):
            raise HTTPException(status_code=400, detail="File must be an image")
        
        # Size limit (10MB)
        if image.size > 10 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Image too large (max 10MB)")
        
        # Process image
        image_data = await image.read()
        image_url = encode_image_to_base64(image_data, image.content_type)
        
        logger.info("Chart analysis request with uploaded image")
        
        result = get_gold_trading_analysis(
            prompt=prompt,
            image_url=image_url,
            max_tokens=max_tokens,
            model=model,
            store=store
        )
        
        return TradingResponse(
            success=True,
            response=result["response"],
            analysis_type="chart_upload",
            timestamp=datetime.utcnow().isoformat(),
            confidence_score=result["confidence_score"],
            trade_ideas=result["trade_ideas"]
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Chart upload analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/trading/news-analysis", response_model=TradingResponse)
async def news_analysis(
    request: NewsAnalysisRequest,
    authenticated: bool = Depends(verify_api_key)
):
    """Real-time news impact analysis for gold trading"""
    try:
        logger.info("News analysis request")
        
        news_prompt = f"""
        NEWS ANALYSIS REQUEST:
        Headline: {request.news_headline}
        Market Context: {request.market_context or "Current gold market conditions"}
        
        Please provide:
        1. Immediate market impact assessment (Bullish/Bearish/Neutral for gold)
        2. Specific trade recommendations with entry/stop/target levels
        3. Risk factors and execution considerations
        4. Time horizon for the trade setup
        """
        
        result = get_gold_trading_analysis(
            prompt=news_prompt,
            max_tokens=request.max_tokens,
            model=request.model,
            store=request.store
        )
        
        return TradingResponse(
            success=True,
            response=result["response"],
            analysis_type="news",
            timestamp=datetime.utcnow().isoformat(),
            confidence_score=result["confidence_score"],
            trade_ideas=result["trade_ideas"]
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"News analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Simple endpoints for quick trading analysis
@app.post("/trading/quick", response_model=TradingResponse)
async def quick_trading_analysis(
    prompt: str = Form(...),
    authenticated: bool = Depends(verify_api_key)
):
    """Quick trading analysis endpoint"""
    try:
        result = get_gold_trading_analysis(
            prompt=prompt,
            max_tokens=800,
            model="gpt-4o-mini",
            store=True
        )
        
        return TradingResponse(
            success=True,
            response=result["response"],
            analysis_type="quick",
            timestamp=datetime.utcnow().isoformat(),
            confidence_score=result["confidence_score"],
            trade_ideas=result["trade_ideas"]
        )
        
    except Exception as e:
        logger.error(f"Quick analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

def enhance_prompt_by_type(prompt: str, analysis_type: str) -> str:
    """Enhance prompt based on analysis type"""
    enhancements = {
        "technical": "Focus on technical analysis, chart patterns, and indicator signals. ",
        "news": "Analyze this from a fundamental/news perspective and market impact. ",
        "risk": "Emphasize risk management, position sizing, and potential downsides. ",
        "pattern": "Focus specifically on chart pattern recognition and breakout scenarios. "
    }
    
    return enhancements.get(analysis_type, "") + prompt

# Error handlers
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    logger.warning(f"HTTP exception: {exc.status_code} - {exc.detail}")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": exc.detail,
            "timestamp": datetime.utcnow().isoformat()
        }
    )

@app.exception_handler(Exception)
async def general_exception_handler(request, exc):
    logger.error(f"Unexpected error: {exc}")
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": "Internal server error",
            "timestamp": datetime.utcnow().isoformat()
        }
    )

# Application startup
@app.on_event("startup")
async def startup_event():
    app.state.start_time = time.time()
    logger.info("Gold Trading API started successfully with OpenAI")

if __name__ == "__main__":
    uvicorn.run(
        "api:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", 8000)),
        reload=os.getenv("ENVIRONMENT") != "production",
        log_level=os.getenv("LOG_LEVEL", "info"),
        workers=int(os.getenv("WORKERS", 1)) if os.getenv("ENVIRONMENT") == "production" else 1
    )