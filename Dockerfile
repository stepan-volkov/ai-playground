# Dockerfile for solar system simulation
FROM ubuntu:22.04

# Install Python 3.13
RUN apt-get update && apt-get install -y \
    software-properties-common \
    && add-apt-repository ppa:deadsnakes/ppa -y \
    && apt-get update \
    && apt-get install -y python3.13 python3.13-dev python3.13-venv

# Set Python 3.13 as default
RUN update-alternatives --install /usr/bin/python3 python3 /usr/bin/python3.13 1

# Install dependencies
RUN apt-get install -y \
    python3-pip \
    git \
    cmake \
    libsdl2-dev \
    libsdl2-image-dev \
    libsdl2-mixer-dev \
    libsdl2-ttf-dev \
    libportmidi-dev \
    libswscale-dev \
    libavformat-dev \
    libavcodec-dev \
    libfreetype6-dev

# Create and activate virtual environment
RUN python3.13 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Install pygame
RUN pip install pygame

# Copy the application
WORKDIR /app
COPY . /app

# Install application dependencies
RUN pip install -r requirements.txt 2>/dev/null || echo "No requirements.txt found"

# Run the simulation
CMD ["python3", "solar_system.py"]