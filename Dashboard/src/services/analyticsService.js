/**
 * Analytics and Data Downsampling Service for ESP32 Sensor Data
 */

export const DEFAULT_THRESHOLDS = {
  tempHigh: 35.0,    // °C
  tempWarning: 32.0, // °C
  humidityHigh: 85,  // %
  humidityLow: 40,   // %
  mq2Warning: 500,   // Smoke/LPG
  mq2Critical: 700,
  mq3Warning: 500,   // Alcohol
  mq3Critical: 700,
  mq4Warning: 150,   // Methane
  mq4Critical: 250,
};

/**
 * Ngưỡng gas_index_pct mà ESP32 thực sự dùng để gán mức cảnh báo (getKMeansLable()).
 * Nguồn duy nhất: retrain_report.json -> deployed_bounds_pct, và ML_core1.ino định nghĩa
 * ba literal ALARM_BOUND_* khớp nhau. verify_firmware_port.py assert điều đó.
 * Đây là ngưỡng TƯƠNG ĐỐI theo phân bố của chính thiết bị, không phải nồng độ ppm.
 */
export const GAS_LEVEL_BOUNDS_PCT = {
  l0ToL1: -1.8,
  l1ToL2: 1.5,   // hạ từ 2.68 xuống 1.5 ngày 2026-12-17: ramp +3%/60ph bắt được 80.7% thay vì 33.7%
  l2ToL3: 19.8,
};

/**
 * Downsample / aggregate high-density dataset for smooth chart rendering (History mode)
 */
export function aggregateForChart(data, targetPointCount = 120) {
  if (!data || data.length <= targetPointCount) return data;

  const step = Math.ceil(data.length / targetPointCount);
  const aggregated = [];

  for (let i = 0; i < data.length; i += step) {
    const chunk = data.slice(i, i + step);
    if (chunk.length === 0) continue;

    const avgTemp = chunk.reduce((sum, d) => sum + (d.temp || 0), 0) / chunk.length;
    const avgHum = chunk.reduce((sum, d) => sum + (d.humidity || 0), 0) / chunk.length;
    const avgMq2 = chunk.reduce((sum, d) => sum + (d.mq2 || 0), 0) / chunk.length;
    const avgMq3 = chunk.reduce((sum, d) => sum + (d.mq3 || 0), 0) / chunk.length;
    const avgMq4 = chunk.reduce((sum, d) => sum + (d.mq4 || 0), 0) / chunk.length;
    const avgGasIdx = chunk.reduce((sum, d) => sum + (d.gas_index || 0), 0) / chunk.length;

    const midPoint = chunk[Math.floor(chunk.length / 2)];

    aggregated.push({
      ...midPoint,
      temp: Math.round(avgTemp * 10) / 10,
      humidity: Math.round(avgHum * 10) / 10,
      mq2: Math.round(avgMq2),
      mq3: Math.round(avgMq3),
      mq4: Math.round(avgMq4),
      gas_index: Math.round(avgGasIdx * 10000) / 10000,
    });
  }

  return aggregated;
}
