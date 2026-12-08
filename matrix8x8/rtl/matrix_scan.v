//==============================================================================
// matrix_scan.v
// 8x8 无二极管按键矩阵扫描 + 鬼键(ghost key)歧义处理模块
//
// 工作方式:
//   * 单时钟, 每拍驱动一行(row_drive 独热), 同时采样该行列输入 col_n。
//   * 连续扫描, 8 拍为一轮(ROW_N=8)。
//   * 最后一行采样当拍, 用整轮 8x8 读数做纯组合鬼键判定:
//       任意两行 r1/r2、两列 c1/c2 的四个交点若全为按下,
//       则这四个键标记为歧义(ambiguous), 状态沿用上一轮确认值。
//   * 其余键按本轮读数更新确认状态。
//   * 最后一行采完后的下一拍(<=8 拍内)输出该轮确认键位与歧义位图,
//     frame_valid 单拍脉冲, 每轮仅输出一次, frame_id 为轮次(从 1 起)。
//   * 同步复位 rst_n: 丢弃尚未输出的轮次, 清空确认/歧义状态,
//     行指针回到第 0 行重新扫描。
//
// 可综合性: 全部为时序逻辑(always @(posedge clk))或带完整默认赋值的
//           组合逻辑(always @(*)), 无锁存器; 参数化, 综合后无 tri-state。
//==============================================================================
`timescale 1ns/1ps
module matrix_scan #(
    parameter integer ROW_N = 8,
    parameter integer COL_N = 8
)(
    input  wire                    clk,        // 扫描时钟
    input  wire                    rst_n,      // 同步复位, 低有效

    // 物理矩阵接口
    input  wire [COL_N-1:0]        col_n,      // 列读数, 低电平=按下(低有效)
    output reg  [ROW_N-1:0]        row_drive,  // 行驱动, 独热, 高有效

    // 每轮一次的确认输出
    output reg                      frame_valid,     // 输出有效脉冲(1 拍)
    output reg  [31:0]              frame_id,        // 轮次, 从 1 开始
    output reg  [ROW_N*COL_N-1:0]   keys_confirmed,  // 确认键位, 1=按下
    output reg  [ROW_N*COL_N-1:0]   keys_ambiguous   // 歧义位图, 1=该键有歧义
);

    localparam integer ROW_W = (ROW_N <= 1) ? 1 : $clog2(ROW_N);

    // 当前扫描行指针
    reg [ROW_W-1:0] row_idx;
    // 已采样的本轮读数(1 = 按下), 行 0..ROW_N-2 来自寄存器,
    // 最后一行在判定拍直接取自 col_n 输入
    reg [COL_N-1:0] samples [0:ROW_N-1];
    // 上一轮确认的键位, 歧义键沿用它
    reg [ROW_N*COL_N-1:0] held_state;
    // 轮次计数(已输出的轮数)
    reg [31:0] round_cnt;
    // 帧输出流水: 末行采样拍锁存, 下一拍输出
    reg                       frame_pending;
    reg [31:0]                frame_id_next;
    reg [ROW_N*COL_N-1:0]     confirmed_pending;
    reg [ROW_N*COL_N-1:0]     ghost_pending;

    integer r, c, r1, r2, c1, c2;

    // 组合视图: 本轮完整 8x8 读数(1 = 按下)
    // 最后一行尚未写入寄存器, 直接用当前 col_n
    reg [COL_N-1:0] sample_view [0:ROW_N-1];
    reg [ROW_N*COL_N-1:0] ghost_map;
    reg [ROW_N*COL_N-1:0] confirmed_next;

    // 位图位序约定(全工程统一, 参考模型与网页遵循同一约定):
    //   内部自然索引: 键(r,c) 对应逻辑 bit (r*COL_N + c), r/c 均从 0 起。
    //   sample_view[r][c] 取列总线 col_n[c](低有效已取反), 列号即总线位号。
    //   输出端口 keys_* 的 $display("%b") 字符串: 左为高位(bit63=r7c7),
    //   右为低位(bit0=r0c0), 每行内从左到右 c7..c0。

    always @(*) begin
        for (r = 0; r < ROW_N; r = r + 1) begin
            if (r == ROW_N-1)
                sample_view[r] = ~col_n;          // 低有效输入转高有效
            else
                sample_view[r] = samples[r];
        end

        // 鬼键判定: 枚举所有"两行 x 两列"的矩形,
        // 四个交点全按下则四个键全部置歧义。
        ghost_map = {(ROW_N*COL_N){1'b0}};
        for (r1 = 0; r1 < ROW_N; r1 = r1 + 1) begin
            for (r2 = r1 + 1; r2 < ROW_N; r2 = r2 + 1) begin
                for (c1 = 0; c1 < COL_N; c1 = c1 + 1) begin
                    for (c2 = c1 + 1; c2 < COL_N; c2 = c2 + 1) begin
                        if (sample_view[r1][c1] && sample_view[r1][c2] &&
                            sample_view[r2][c1] && sample_view[r2][c2]) begin
                            ghost_map[r1*COL_N+c1] = 1'b1;
                            ghost_map[r1*COL_N+c2] = 1'b1;
                            ghost_map[r2*COL_N+c1] = 1'b1;
                            ghost_map[r2*COL_N+c2] = 1'b1;
                        end
                    end
                end
            end
        end

        // 确认值: 歧义键沿用上次确认状态, 其余键按本轮读数更新
        confirmed_next = {(ROW_N*COL_N){1'b0}};
        for (r = 0; r < ROW_N; r = r + 1) begin
            for (c = 0; c < COL_N; c = c + 1) begin
                if (ghost_map[r*COL_N+c])
                    confirmed_next[r*COL_N+c] = held_state[r*COL_N+c];
                else
                    confirmed_next[r*COL_N+c] = sample_view[r][c];
            end
        end
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            // 复位: 丢弃未输出轮次, 清空确认状态, 从第一行重新扫
            row_idx       <= {ROW_W{1'b0}};
            round_cnt     <= 32'd0;
            frame_valid   <= 1'b0;
            frame_id      <= 32'd0;
            frame_pending <= 1'b0;
            frame_id_next <= 32'd0;
            confirmed_pending <= {(ROW_N*COL_N){1'b0}};
            ghost_pending     <= {(ROW_N*COL_N){1'b0}};
            held_state    <= {(ROW_N*COL_N){1'b0}};
            keys_confirmed <= {(ROW_N*COL_N){1'b0}};
            keys_ambiguous <= {(ROW_N*COL_N){1'b0}};
            row_drive     <= {{(ROW_N-1){1'b0}}, 1'b1};
            for (r = 0; r < ROW_N; r = r + 1)
                samples[r] <= {COL_N{1'b0}};
        end else begin
            // 帧输出流水: 上一拍末行锁存的结果在本拍输出(单拍脉冲)
            if (frame_pending) begin
                frame_valid     <= 1'b1;
                frame_id        <= frame_id_next;
                keys_confirmed  <= confirmed_pending;
                keys_ambiguous  <= ghost_pending;
                frame_pending   <= 1'b0;
            end else begin
                frame_valid     <= 1'b0;
            end

            if (row_idx == ROW_N-1) begin
                // 本轮最后一行: 锁存采样与判定结果, 下一拍输出
                samples[row_idx]   <= ~col_n;
                frame_pending      <= 1'b1;
                frame_id_next      <= round_cnt + 32'd1;
                confirmed_pending  <= confirmed_next;
                ghost_pending      <= ghost_map;
                held_state         <= confirmed_next;
                round_cnt          <= round_cnt + 32'd1;
                row_idx            <= {ROW_W{1'b0}};
                row_drive          <= {{(ROW_N-1){1'b0}}, 1'b1};
            end else begin
                // 普通行: 锁存列读数, 推进行指针
                samples[row_idx] <= ~col_n;
                row_idx          <= row_idx + 1'b1;
                row_drive        <= {{(ROW_N-1){1'b0}}, 1'b0};
                row_drive[row_idx+1] <= 1'b1;
            end
        end
    end

endmodule
