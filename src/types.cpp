#include "wxarchive/types.hpp"

namespace wxarchive {

const char* to_string(Decision value) {
  switch (value) {
    case Decision::archived:
      return "archived";
    case Decision::pending_continuation:
      return "pending_continuation";
    case Decision::rejected_uncodable:
      return "rejected_uncodable";
  }
  return "unknown";
}

const char* to_string(Reason value) {
  switch (value) {
    case Reason::ok:
      return "ok";
    case Reason::truncated_at_boundary:
      return "truncated_at_boundary";
    case Reason::boundary_length_mismatch:
      return "boundary_length_mismatch";
    case Reason::empty_body:
      return "empty_body";
    case Reason::invalid_message_type:
      return "invalid_message_type";
    case Reason::message_type_mismatch:
      return "message_type_mismatch";
    case Reason::station_mismatch:
      return "station_mismatch";
    case Reason::nonstandard_time:
      return "nonstandard_time";
    case Reason::time_out_of_range:
      return "time_out_of_range";
    case Reason::duplicate_time:
      return "duplicate_time";
    case Reason::nonstandard_wind:
      return "nonstandard_wind";
    case Reason::wind_out_of_range:
      return "wind_out_of_range";
    case Reason::duplicate_wind:
      return "duplicate_wind";
    case Reason::nonstandard_visibility:
      return "nonstandard_visibility";
    case Reason::visibility_out_of_range:
      return "visibility_out_of_range";
    case Reason::duplicate_visibility:
      return "duplicate_visibility";
    case Reason::nonstandard_qnh:
      return "nonstandard_qnh";
    case Reason::qnh_out_of_range:
      return "qnh_out_of_range";
    case Reason::duplicate_qnh:
      return "duplicate_qnh";
    case Reason::unit_mismatch:
      return "unit_mismatch";
    case Reason::body_too_large:
      return "body_too_large";
    case Reason::io_error:
      return "io_error";
    case Reason::internal_error:
      return "internal_error";
  }
  return "internal_error";
}

const char* to_string(MessageType value) {
  switch (value) {
    case MessageType::metar:
      return "METAR";
    case MessageType::speci:
      return "SPECI";
    case MessageType::unknown:
      return "UNKNOWN";
  }
  return "UNKNOWN";
}

const char* reason_detail(Reason value) {
  switch (value) {
    case Reason::ok:
      return "encoded";
    case Reason::truncated_at_boundary:
      return "message boundary declares an incomplete report; retained as pending continuation";
    case Reason::boundary_length_mismatch:
      return "declared source boundary length differs from body byte length";
    case Reason::empty_body:
      return "report body is empty";
    case Reason::invalid_message_type:
      return "body does not start with METAR or SPECI";
    case Reason::message_type_mismatch:
      return "declared message type differs from the body";
    case Reason::station_mismatch:
      return "declared station differs from the body station group";
    case Reason::nonstandard_time:
      return "time group is not a standard ddhhmmZ group";
    case Reason::time_out_of_range:
      return "time group contains an impossible day, hour, or minute";
    case Reason::duplicate_time:
      return "more than one time group was found";
    case Reason::nonstandard_wind:
      return "wind group does not match dddffKT, dddffGggKT, VRBffKT, or MPS form";
    case Reason::wind_out_of_range:
      return "wind direction, speed, or gust exceeds the supported encoding range";
    case Reason::duplicate_wind:
      return "more than one wind group was found";
    case Reason::nonstandard_visibility:
      return "visibility token is not a standard metric, statute-mile, or kilometre form";
    case Reason::visibility_out_of_range:
      return "visibility exceeds the supported encoding range";
    case Reason::duplicate_visibility:
      return "more than one prevailing visibility group was found";
    case Reason::nonstandard_qnh:
      return "QNH group is not Qhhhh(.h) or Ahhhh";
    case Reason::qnh_out_of_range:
      return "QNH exceeds the supported encoding range";
    case Reason::duplicate_qnh:
      return "more than one QNH group was found";
    case Reason::unit_mismatch:
      return "body unit differs from the declared unit hint";
    case Reason::body_too_large:
      return "report body exceeds the frame payload limit";
    case Reason::io_error:
      return "archive I/O failure";
    case Reason::internal_error:
      return "internal archive error";
  }
  return "internal archive error";
}

}  // namespace wxarchive
