import {
  Chart,
  LinearScale,
  LineElement,
  PointElement,
  ScatterController,
  Tooltip,
} from "chart.js";
import { useEffect, useRef } from "react";
import { percent } from "@/shared/lib/format";
import type { CalibrationSeries } from "./calibration-data";

Chart.register(
  ScatterController,
  PointElement,
  LineElement,
  LinearScale,
  Tooltip,
);

type Point = CalibrationSeries["points"][number];

export default function ReliabilityChart({
  series,
}: {
  series: CalibrationSeries[];
}) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    if (!canvas.current) return;
    const axis = {
      type: "linear" as const,
      min: 0,
      max: 1,
      ticks: {
        stepSize: 0.25,
        callback: (value: string | number) => percent(Number(value)),
      },
    };
    const chart = new Chart<"scatter", (Point | { x: number; y: number })[]>(
      canvas.current,
      {
        type: "scatter",
        data: {
          datasets: [
            {
              label: "Perfect calibration",
              data: [
                { x: 0, y: 0 },
                { x: 1, y: 1 },
              ],
              showLine: true,
              borderColor: "#78716c",
              borderDash: [4, 4],
              borderWidth: 1,
              pointRadius: 0,
              pointHitRadius: 0,
              order: 2,
            },
            ...series.map((row) => ({
              label: row.title,
              data: row.points,
              pointStyle: row.pointStyle,
              pointRadius: row.published ? 8 : 5,
              pointBackgroundColor: row.published ? "transparent" : row.color,
              pointBorderColor: row.color,
              pointBorderWidth: 2,
              clip: 10,
              order: row.published ? 0 : 1,
            })),
          ],
        },
        options: {
          animation: false,
          maintainAspectRatio: false,
          scales: {
            x: { ...axis, title: { display: true, text: "Mean confidence" } },
            y: {
              ...axis,
              title: { display: true, text: "Observed frequency" },
            },
          },
          plugins: {
            tooltip: {
              filter: (item) => item.datasetIndex > 0,
              callbacks: {
                title: ([item]) => item?.dataset.label ?? "",
                label: (item) => {
                  const bin = item.raw as Point;
                  return [
                    `${bin.range} bin · n = ${bin.n}`,
                    `${percent(bin.x)} mean confidence · ${percent(bin.y)} observed`,
                  ];
                },
              },
            },
          },
        },
      },
    );
    return () => chart.destroy();
  }, [series]);

  return (
    <div className="relative h-64 min-w-0">
      <canvas
        role="img"
        aria-label="Reliability diagram of mean confidence against observed frequency. Data in Bin details."
        ref={canvas}
      />
    </div>
  );
}
