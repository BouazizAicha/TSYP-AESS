FROM ros:humble-ros-base

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      ros-humble-foxglove-bridge \
      ros-humble-foxglove-msgs \
      ros-humble-tf2-ros \
      ros-humble-diagnostic-msgs \
      python3-pip \
      python3-numpy \
    && rm -rf /var/lib/apt/lists/*

# paho-mqtt 2.x + cryptography (TLS mutuel, signatures Ed25519)
RUN pip3 install --no-cache-dir "paho-mqtt>=2.1,<3" "cryptography>=42"

WORKDIR /app
COPY . /app/

RUN sed -i 's/\r$//' /app/entrypoint.sh && chmod +x /app/entrypoint.sh

EXPOSE 8765
ENTRYPOINT ["/app/entrypoint.sh"]
