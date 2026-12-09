// src/shared/format.ts
var STATUS_ORDER = ["normal", "watch", "alarm", "offline"];
var STATUS_META = {
  normal: { label: "\u6B63\u5E38", hint: "\u8BFB\u6570\u4F4D\u4E8E\u6807\u51C6\u533A\u95F4" },
  watch: { label: "\u5173\u6CE8", hint: "\u63A5\u8FD1\u9608\u503C\uFF0C\u9700\u52A0\u5F3A\u5DE1\u68C0" },
  alarm: { label: "\u5F02\u5E38", hint: "\u8D85\u51FA\u9608\u503C\uFF0C\u5DF2\u89E6\u53D1\u5904\u7F6E" },
  offline: { label: "\u79BB\u7EBF", hint: "\u91C7\u96C6\u94FE\u8DEF\u4E2D\u65AD\uFF0C\u5F85\u73B0\u573A\u6838\u5B9E" }
};
function formatReadingValue(record) {
  const { value, unit } = record.reading;
  if (unit === "") return String(value);
  return `${value} ${unit}`;
}
function expectedRuleCell(rule, field) {
  switch (field) {
    case "code":
      return rule.code;
    case "itemName":
      return rule.itemName;
    case "unit":
      return rule.unit;
    case "rangeText":
      return rule.rangeText;
    case "methodCycle":
      return `${rule.method} \xB7 ${rule.cycle}`;
    case "helpLabel":
      return rule.helpLabel;
    default:
      return "";
  }
}
function expectedDeviceCell(device, field) {
  switch (field) {
    case "deviceCode":
      return device.deviceCode;
    case "deviceName":
      return device.deviceName;
    case "reading":
      return formatReadingValue(device);
    case "status":
      return STATUS_META[device.status].label;
    case "locationModel":
      return `${device.location} \xB7 ${device.model}`;
    case "checkedAt":
      return device.checkedAt;
    case "manualLabel":
      return device.manualLabel;
    default:
      return "";
  }
}
function normalizeText(value) {
  return value.replace(/\s+/g, "").trim();
}
export {
  STATUS_META,
  STATUS_ORDER,
  expectedDeviceCell,
  expectedRuleCell,
  formatReadingValue,
  normalizeText
};
