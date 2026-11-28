"use client";

import { useEffect, useRef } from "react";
import * as echarts from "echarts";

type Props = {
  categories: string[];
  values: number[];
  kind: "bar" | "line";
  name?: string;
};

// 只有"第一列是维度、后面有一列数字、行数 2–50"时才画图
export default function Chart({ categories, values, kind, name }: Props) {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!box.current) return;
    const chart = echarts.init(box.current);
    chart.setOption({
      grid: { left: 12, right: 20, top: 28, bottom: 8, containLabel: true },
      tooltip: { trigger: "axis", valueFormatter: (v: unknown) => Number(v).toLocaleString("zh-CN") },
      xAxis: {
        type: "category",
        data: categories,
        axisLabel: { rotate: categories.length > 8 ? 30 : 0, fontSize: 11 },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        axisLabel: {
          fontSize: 11,
          formatter: (v: number) =>
            Math.abs(v) >= 10000 ? `${(v / 10000).toFixed(0)}万` : String(v),
        },
        splitLine: { lineStyle: { color: "#f4f4f5" } },
      },
      series: [
        {
          name: name ?? "数值",
          type: kind,
          data: values,
          smooth: kind === "line",
          symbolSize: 5,
          itemStyle: { color: "#6366f1", borderRadius: kind === "bar" ? [3, 3, 0, 0] : 0 },
          areaStyle:
            kind === "line"
              ? { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: "rgba(99,102,241,0.18)" },
                  { offset: 1, color: "rgba(99,102,241,0.01)" },
                ]) }
              : undefined,
        },
      ],
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [categories, values, kind, name]);

  return <div ref={box} className="h-72 w-full" role="img" aria-label="查询结果图表" />;
}
