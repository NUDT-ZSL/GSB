#ifdef NDEBUG
#undef NDEBUG
#endif

#include "facility_kernel/facility_kernel.h"

#include <cassert>
#include <iostream>
#include <string>

namespace {

std::string process_once(const std::string &data) {
  fk_options options;
  fk_options_init(&options);
  fk_result *result = nullptr;
  const fk_status status =
      fk_process_snapshot(data.data(), data.size(), &options, &result);
  assert(status == FK_OK);
  assert(result != nullptr && result->json != nullptr);
  const std::string json = result->json;
  fk_result_free(result);
  return json;
}

std::string process_fixed_chunks(const std::string &data, size_t chunk_size) {
  fk_options options;
  fk_options_init(&options);
  fk_session *session = nullptr;
  assert(fk_session_create(&options, &session) == FK_OK);

  for (size_t offset = 0; offset < data.size(); offset += chunk_size) {
    const size_t length = std::min(chunk_size, data.size() - offset);
    assert(fk_session_feed(session, data.data() + offset, length) == FK_OK);
  }

  fk_result *result = nullptr;
  assert(fk_session_finish(session, &result) == FK_OK);
  const std::string json = result->json;
  fk_result_free(result);
  fk_session_destroy(session);
  return json;
}

std::string process_two_chunks(const std::string &data, size_t cut) {
  fk_options options;
  fk_options_init(&options);
  fk_session *session = nullptr;
  assert(fk_session_create(&options, &session) == FK_OK);
  assert(fk_session_feed(session, data.data(), cut) == FK_OK);
  assert(fk_session_feed(session, data.data() + cut, data.size() - cut) == FK_OK);
  fk_result *result = nullptr;
  assert(fk_session_finish(session, &result) == FK_OK);
  const std::string json = result->json;
  fk_result_free(result);
  fk_session_destroy(session);
  return json;
}

bool contains(const std::string &haystack, const std::string &needle) {
  return haystack.find(needle) != std::string::npos;
}

} // namespace

int main() {
  assert(std::string(fk_version()).find("facility-kernel") != std::string::npos);

  const std::string stream =
      "FAC/1|ID=FAC-000001|D=朝阳区·第一辖区|H=08:00-18:00|C=120|S=OPEN|N=阳光社区健身中心\n"
      "FAC/1|ID=FAC-000002|D=海淀区|H=09:00-17:30|C=80|S=CLOSED|N=海淀图书阅览室\n"
      "FAC/1|ID=FAC-000001|D=朝阳区·第一辖区|H=08:00-18:00|C=120|S=OPEN|N=阳光社区健身中心\n";

  const std::string whole = process_once(stream);
  assert(contains(whole, "\"unique_facilities\": 2"));
  assert(contains(whole, "\"duplicate_records\": 1"));
  assert(contains(whole, "\"candidate_facilities\": 1"));
  assert(contains(whole, "\"available_slots\": 120"));
  assert(contains(whole, "阳光社区健身中心"));
  assert(contains(whole, "朝阳区·第一辖区"));

  for (size_t cut = 0; cut <= stream.size(); ++cut) {
    const std::string chunked = process_two_chunks(stream, cut);
    assert(chunked == whole);
  }

  for (size_t chunk_size = 1; chunk_size <= 17; ++chunk_size) {
    assert(process_fixed_chunks(stream, chunk_size) == whole);
  }

  const std::string other =
      "FAC/1|ID=XT-B-0001|D=协同乙辖区|H=07:30-20:00|C=240|S=OPEN|N=邻里食堂\n";
  const std::string a_first = process_once(stream);
  const std::string b_first = process_once(other);
  const std::string a_after_b = process_once(stream);
  const std::string b_after_a = process_once(other);
  assert(a_after_b == a_first);
  assert(b_after_a == b_first);
  assert(a_first != b_first);

  assert(fk_session_feed(nullptr, stream.data(), stream.size()) ==
         FK_INVALID_ARGUMENT);
  assert(fk_process_snapshot(nullptr, 0, nullptr, nullptr) ==
         FK_INVALID_ARGUMENT);

  std::cout << "fk_tests: all kernel consistency and crosstalk tests passed\n";
  return 0;
}
