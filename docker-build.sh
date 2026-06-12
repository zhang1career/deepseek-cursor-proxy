#!/bin/bash

set -e

# Configuration
IMAGE_NAME="deepseek-cursor-proxy"
IMAGE_TAG="latest"

echo "🏗️  Building DeepSeek Cursor Proxy Docker Image..."

if [ ! -f "requirements.txt" ]; then
    echo "❌ Error: requirements.txt not found"
    exit 1
fi

if [ ! -f "pyproject.toml" ]; then
    echo "❌ Error: pyproject.toml not found"
    exit 1
fi

if [ ! -f "src/deepseek_cursor_proxy/server.py" ]; then
    echo "❌ Error: application source not found"
    exit 1
fi

echo "✅ Project files detected"

echo "🐳 Building Docker image: $IMAGE_NAME:$IMAGE_TAG"
docker build -t "$IMAGE_NAME:$IMAGE_TAG" .

if [ ! -z "$1" ]; then
    VERSION_TAG="$1"
    docker tag "$IMAGE_NAME:$IMAGE_TAG" "$IMAGE_NAME:$VERSION_TAG"
    echo "🏷️  Tagged image as: $IMAGE_NAME:$VERSION_TAG"
fi

echo "🧹 Cleaning up dangling Docker images..."
docker image prune -f

echo "✅ Docker image built successfully!"
echo "   Image: $IMAGE_NAME:$IMAGE_TAG"
echo ""
echo "🚀 Run with:"
echo "   docker run --rm -p 9000:9000 -v deepseek-proxy-data:/data $IMAGE_NAME:$IMAGE_TAG"
echo ""
echo "   # Then expose to Cursor via host ngrok:"
echo "   ngrok http 9000"
