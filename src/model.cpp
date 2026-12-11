#include "gsb/model.h"

namespace gsb {

const char* rejectCategoryToken(RejectCategory category) noexcept {
  switch (category) {
    case RejectCategory::CharsetMismatch:
      return "charset_mismatch";
    case RejectCategory::BrokenContinuation:
      return "broken_continuation";
    case RejectCategory::LengthMismatch:
      return "length_mismatch";
    case RejectCategory::StructureUnclosed:
      return "structure_unclosed";
    case RejectCategory::CancelTargetMissing:
      return "cancel_target_missing";
  }
  return "unknown";
}

const char* rejectCategoryText(RejectCategory category) noexcept {
  switch (category) {
    case RejectCategory::CharsetMismatch:
      return "字符集不符";
    case RejectCategory::BrokenContinuation:
      return "续接序列断裂";
    case RejectCategory::LengthMismatch:
      return "长度字段与实际字节不符";
    case RejectCategory::StructureUnclosed:
      return "结构未闭合";
    case RejectCategory::CancelTargetMissing:
      return "撤销指向不存在作业段";
  }
  return "未知";
}

}  // namespace gsb
