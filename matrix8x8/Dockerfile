FROM debian:bookworm-slim

# 仿真/综合/网页所需工具全部走 apt, 镜像内可离线复现
RUN apt-get update && apt-get install -y --no-install-recommends \
        iverilog \
        yosys \
        python3 \
        python3-flask \
        make \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY . /app

# 构建期自测: 生成演示激励 -> 仿真 -> 参考模型对照 -> 综合检查
RUN chmod +x sim/run_sim.sh tools/selftest.sh \
    && python3 demos/gen_demo.py \
    && ./tools/selftest.sh

EXPOSE 8080
CMD ["python3", "web/app.py"]
