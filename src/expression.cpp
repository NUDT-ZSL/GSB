#include "nightpatrol/expression.hpp"

#include <cmath>
#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <stdexcept>
#include <string>
#include <vector>

namespace nightpatrol {

namespace {

struct Token {
  enum Type { End, Number, String, Word, Symbol } type = End;
  std::string text;
  double number = 0.0;
  std::size_t offset = 0;
  std::size_t end = 0;
};

std::string upper_ascii(std::string value) {
  for (char& ch : value) ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
  return value;
}

bool equals_word(const Token& token, const char* expected) {
  if (token.type != Token::Word) return false;
  return upper_ascii(token.text) == upper_ascii(expected);
}

bool is_and_token(const Token& token) {
  return equals_word(token, "AND") || token.text == "与" || token.text == "且" ||
         (token.type == Token::Symbol && token.text == "&&");
}

bool is_or_token(const Token& token) {
  return equals_word(token, "OR") || token.text == "或" ||
         (token.type == Token::Symbol && token.text == "||");
}

bool is_not_token(const Token& token) {
  return equals_word(token, "NOT") || token.text == "非" ||
         (token.type == Token::Symbol && token.text == "!");
}

std::vector<Token> tokenize(const std::string& source) {
  std::vector<Token> tokens;
  std::size_t pos = 0;
  const std::size_t size = source.size();

  auto push_symbol = [&](const std::string& text, std::size_t start, std::size_t end) {
    Token token;
    token.type = Token::Symbol;
    token.text = text;
    token.offset = start;
    token.end = end;
    tokens.push_back(std::move(token));
  };

  while (pos < size) {
    unsigned char ch = static_cast<unsigned char>(source[pos]);
    if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') {
      ++pos;
      continue;
    }
    if (ch == 0xE3 && pos + 2 < size &&
        static_cast<unsigned char>(source[pos + 1]) == 0x80 &&
        static_cast<unsigned char>(source[pos + 2]) == 0x80) {
      pos += 3;
      continue;
    }

    std::size_t start = pos;
    if (ch == '"' || ch == '\'') {
      char quote = static_cast<char>(ch);
      ++pos;
      std::string value;
      while (pos < size && source[pos] != quote) {
        if (source[pos] == '\\' && pos + 1 < size) {
          char escaped = source[pos + 1];
          pos += 2;
          if (escaped == 'n') value.push_back('\n');
          else if (escaped == 't') value.push_back('\t');
          else if (escaped == 'r') value.push_back('\r');
          else value.push_back(escaped);
        } else {
          value.push_back(source[pos++]);
        }
      }
      if (pos >= size) throw std::runtime_error("unterminated expression string");
      ++pos;
      Token token;
      token.type = Token::String;
      token.text = std::move(value);
      token.offset = start;
      token.end = pos;
      tokens.push_back(std::move(token));
      continue;
    }

    if (std::isdigit(ch) || (ch == '.' && pos + 1 < size && std::isdigit(static_cast<unsigned char>(source[pos + 1])))) {
      while (pos < size && ((source[pos] >= '0' && source[pos] <= '9') || source[pos] == '.')) ++pos;
      if (pos < size && (source[pos] == 'e' || source[pos] == 'E')) {
        ++pos;
        if (pos < size && (source[pos] == '+' || source[pos] == '-')) ++pos;
        while (pos < size && source[pos] >= '0' && source[pos] <= '9') ++pos;
      }
      Token token;
      token.type = Token::Number;
      token.text = source.substr(start, pos - start);
      token.number = std::stod(token.text);
      token.offset = start;
      token.end = pos;
      tokens.push_back(std::move(token));
      continue;
    }

    if (std::isalpha(ch) || ch == '_' || ch >= 0x80) {
      while (pos < size) {
        unsigned char current = static_cast<unsigned char>(source[pos]);
        if (std::isalnum(current) || current == '_') {
          ++pos;
          continue;
        }
        if (current >= 0x80) {
          std::size_t length = 1;
          unsigned code = current;
          if ((current & 0xE0) == 0xC0 && pos + 1 < size) length = 2;
          else if ((current & 0xF0) == 0xE0 && pos + 2 < size) length = 3;
          else if ((current & 0xF8) == 0xF0 && pos + 3 < size) length = 4;
          for (std::size_t i = 1; i < length; ++i) code = (code << 6) | (static_cast<unsigned char>(source[pos + i]) & 0x3F);
          if (length == 3 && (code == 0x4E0E || code == 0x4E14 || code == 0x6216 || code == 0x975E) &&
              pos > start) {
            break;
          }
          pos += length;
          continue;
        }
        break;
      }
      Token token;
      token.type = Token::Word;
      token.text = source.substr(start, pos - start);
      token.offset = start;
      token.end = pos;
      tokens.push_back(std::move(token));
      continue;
    }

    if (pos + 1 < size) {
      std::string two = source.substr(pos, 2);
      if (two == "&&" || two == "||" || two == ">=" || two == "<=" || two == "==" || two == "!=") {
        push_symbol(two, start, pos + 2);
        pos += 2;
        continue;
      }
    }
    if (ch == 0xE2 && pos + 2 < size) {
      std::string utf8 = source.substr(pos, 3);
      if (utf8 == "\xE2\x88\x88") { push_symbol("IN", start, pos + 3); pos += 3; continue; }
      if (utf8 == "\xE2\x89\xA5") { push_symbol(">=", start, pos + 3); pos += 3; continue; }
      if (utf8 == "\xE2\x89\xA4") { push_symbol("<=", start, pos + 3); pos += 3; continue; }
      if (utf8 == "\xE2\x89\xA0") { push_symbol("!=", start, pos + 3); pos += 3; continue; }
      if (utf8 == "\xE2\x88\xA7") { push_symbol("AND", start, pos + 3); pos += 3; continue; }
      if (utf8 == "\xE2\x88\xA8") { push_symbol("OR", start, pos + 3); pos += 3; continue; }
    }
    if (ch == 0xC2 && pos + 1 < size && static_cast<unsigned char>(source[pos + 1]) == 0xAC) {
      push_symbol("NOT", start, pos + 2);
      pos += 2;
      continue;
    }

    push_symbol(std::string(1, static_cast<char>(ch)), start, pos + 1);
    ++pos;
  }

  Token end;
  end.type = Token::End;
  end.offset = size;
  end.end = size;
  tokens.push_back(end);
  return tokens;
}

FieldKind map_field(const std::string& word) {
  std::string key = upper_ascii(word);
  if (key == "BRIGHTNESS" || key == "BRIGHTNESS_VALUE" || key == "BRIGHTNESS_MAG" ||
      key == "LUMINANCE" || key == "MAGNITUDE" || key == "BRIGHT" || word == "亮度" ||
      word == "亮度阈值") {
    return FieldKind::Brightness;
  }
  if (key == "AZIMUTH" || key == "AZ" || key == "AZIMUTH_DEG" || key == "BEARING" ||
      key == "DIRECTION" || word == "方位" || word == "方位角") {
    return FieldKind::Azimuth;
  }
  if (key == "ALTITUDE" || key == "ALT" || key == "ELEVATION" || key == "HEIGHT" ||
      key == "ALTITUDE_M" || word == "高度" || word == "海拔" || word == "仰角") {
    return FieldKind::Altitude;
  }
  if (key == "TIME" || key == "TIME_OF_DAY" || key == "TIME_MINUTE" || key == "TIMEVALUE" ||
      key == "PERIOD" || key == "SLOT" || key == "HOUR" || word == "时段" || word == "时间") {
    return FieldKind::Time;
  }
  if (key == "MARKER" || key == "MARKER_BITS" || key == "MARK_BITS" || key == "MARK_BIT" ||
      key == "FLAGS" || key == "FLAG" || key == "MARK" || word == "标记位" || word == "标记") {
    return FieldKind::Marker;
  }
  throw std::runtime_error("unknown target field in expression: " + word);
}

CompareOperator map_comparator(const Token& token) {
  if (token.type == Token::Symbol) {
    if (token.text == ">=") return CompareOperator::GreaterEqual;
    if (token.text == ">") return CompareOperator::Greater;
    if (token.text == "<=") return CompareOperator::LessEqual;
    if (token.text == "<") return CompareOperator::Less;
    if (token.text == "==" || token.text == "=") return CompareOperator::Equal;
    if (token.text == "!=") return CompareOperator::NotEqual;
  }
  std::string key = upper_ascii(token.text);
  if (key == "GE") return CompareOperator::GreaterEqual;
  if (key == "GT") return CompareOperator::Greater;
  if (key == "LE") return CompareOperator::LessEqual;
  if (key == "LT") return CompareOperator::Less;
  if (key == "EQ") return CompareOperator::Equal;
  if (key == "NE") return CompareOperator::NotEqual;
  throw std::runtime_error("unsupported comparator: " + token.text);
}

bool is_comparator_token(const Token& token) {
  if (token.type == Token::Symbol) {
    return token.text == ">=" || token.text == ">" || token.text == "<=" ||
           token.text == "<" || token.text == "==" || token.text == "=" ||
           token.text == "!=";
  }
  if (token.type == Token::Word) {
    std::string key = upper_ascii(token.text);
    return key == "GE" || key == "GT" || key == "LE" || key == "LT" ||
           key == "EQ" || key == "NE";
  }
  return false;
}

double scalar_value(const Token& token, FieldKind field) {
  if (token.type == Token::Number) return token.number;
  if (token.type == Token::String) {
    if (field == FieldKind::Time) return parse_clock_minutes(token.text);
    try {
      return std::stod(token.text);
    } catch (...) {
      throw std::runtime_error("invalid numeric constant: " + token.text);
    }
  }
  if (token.type == Token::Word && equals_word(token, "TRUE")) return 1.0;
  if (token.type == Token::Word && equals_word(token, "FALSE")) return 0.0;
  throw std::runtime_error("expected numeric or string constant");
}

class Parser {
 public:
  Parser(std::string source, std::vector<Token> tokens, Expression& expression)
      : source_(std::move(source)), tokens_(std::move(tokens)), expression_(expression) {}

  int parse() {
    int root = parse_or();
    if (current().type != Token::End) {
      throw std::runtime_error("unexpected trailing token '" + current().text + "'");
    }
    return root;
  }

 private:
  std::string source_;
  std::vector<Token> tokens_;
  std::size_t pos_ = 0;
  Expression& expression_;

  const Token& current() const { return tokens_[std::min(pos_, tokens_.size() - 1)]; }

  const Token& advance() { return tokens_[pos_++]; }

  bool accept_symbol(const char* symbol) {
    if (current().type == Token::Symbol && current().text == symbol) {
      ++pos_;
      return true;
    }
    return false;
  }

  bool accept_word(const char* word) {
    if (equals_word(current(), word)) {
      ++pos_;
      return true;
    }
    return false;
  }

  void expect_symbol(const char* symbol) {
    if (!accept_symbol(symbol)) {
      throw std::runtime_error("expected '" + std::string(symbol) + "' near '" + current().text + "'");
    }
  }

  int add_node(SyntaxNode node) {
    expression_.nodes.push_back(std::move(node));
    return static_cast<int>(expression_.nodes.size()) - 1;
  }

  int add_atom(Atom atom) {
    expression_.atoms.push_back(std::move(atom));
    SyntaxNode node;
    node.kind = NodeKind::Atom;
    node.atom_index = static_cast<int>(expression_.atoms.size()) - 1;
    return add_node(node);
  }

  int parse_or() {
    int left = parse_and();
    while (is_or_token(current())) {
      advance();
      int right = parse_and();
      SyntaxNode node;
      node.kind = NodeKind::Or;
      node.left = left;
      node.right = right;
      left = add_node(node);
    }
    return left;
  }

  int parse_and() {
    int left = parse_not();
    while (is_and_token(current())) {
      advance();
      int right = parse_not();
      SyntaxNode node;
      node.kind = NodeKind::And;
      node.left = left;
      node.right = right;
      left = add_node(node);
    }
    return left;
  }

  int parse_not() {
    if (is_not_token(current())) {
      advance();
      int operand = parse_not();
      SyntaxNode node;
      node.kind = NodeKind::Not;
      node.left = operand;
      return add_node(node);
    }
    return parse_primary();
  }

  int parse_primary() {
    const Token& token = current();
    if (token.type == Token::Symbol && token.text == "(") {
      advance();
      int value = parse_or();
      if (current().type != Token::Symbol || current().text != ")") {
        throw std::runtime_error("missing closing parenthesis near '" + current().text + "'");
      }
      advance();
      if (is_comparator_token(current())) {
        CompareOperator op = map_comparator(current());
        advance();
        SyntaxNode& grouped = expression_.nodes[value];
        if (grouped.kind != NodeKind::Atom) {
          throw std::runtime_error("comparison after parenthesized Boolean expression is not supported");
        }
        Atom& atom = expression_.atoms[grouped.atom_index];
        double expected = parse_constant(atom.field);
        if (atom.kind != AtomKind::BitTest) {
          throw std::runtime_error("comparison after parenthesized expression is only supported for marker bit tests");
        }
        atom.kind = AtomKind::Comparison;
        atom.op = op;
        atom.value = expected;
      }
      return value;
    }
    if (equals_word(token, "TRUE") || token.text == "真") {
      advance();
      SyntaxNode node;
      node.kind = NodeKind::Constant;
      node.constant_value = true;
      return add_node(node);
    }
    if (equals_word(token, "FALSE") || token.text == "假") {
      advance();
      SyntaxNode node;
      node.kind = NodeKind::Constant;
      node.constant_value = false;
      return add_node(node);
    }
    if (token.type == Token::Number && (token.text == "0" || token.text == "1")) {
      advance();
      SyntaxNode node;
      node.kind = NodeKind::Constant;
      node.constant_value = token.text == "1";
      return add_node(node);
    }
    if (token.type == Token::Word || (token.type == Token::Symbol && token.text == "IN")) {
      return parse_atom();
    }
    throw std::runtime_error("unexpected token '" + token.text + "' in expression");
  }

  double parse_constant(FieldKind field) {
    if (current().type == Token::Symbol && (current().text == "+" || current().text == "-")) {
      bool negative = current().text == "-";
      advance();
      double value = scalar_value(current(), field);
      advance();
      return negative ? -value : value;
    }
    double value = scalar_value(current(), field);
    advance();
    return value;
  }

  std::string source_span(std::size_t start, const Token& last) const {
    std::size_t end = std::min(last.end, source_.size());
    return source_.substr(start, end - start);
  }

  int parse_atom() {
    const Token& field_token = current();
    FieldKind field = map_field(field_token.text);
    std::size_t start = field_token.offset;
    advance();

    if (equals_word(current(), "BETWEEN") || equals_word(current(), "BETWEEN_NUM")) {
      advance();
      double low = parse_constant(field);
      if (!is_and_token(current())) throw std::runtime_error("BETWEEN requires AND between bounds");
      advance();
      double high = parse_constant(field);
      Atom atom;
      atom.kind = AtomKind::Interval;
      atom.field = field;
      atom.low = low;
      atom.high = high;
      atom.circular = (field == FieldKind::Azimuth || field == FieldKind::Time) && low > high;
      atom.source = source_span(start, tokens_[pos_ - 1]);
      return add_atom(std::move(atom));
    }

    if (equals_word(current(), "IN") || (current().type == Token::Symbol && current().text == "IN")) {
      advance();
      char opening = current().type == Token::Symbol ? current().text[0] : '\0';
      if (opening != '[' && opening != '(') throw std::runtime_error("IN requires an interval list");
      advance();
      double low = parse_constant(field);
      if (!accept_symbol(",")) throw std::runtime_error("IN interval requires a comma");
      double high = parse_constant(field);
      if (!(accept_symbol("]") || accept_symbol(")"))) {
        throw std::runtime_error("IN interval is not closed");
      }
      Atom atom;
      atom.kind = AtomKind::Interval;
      atom.field = field;
      atom.low = low;
      atom.high = high;
      atom.circular = (field == FieldKind::Azimuth || field == FieldKind::Time) && low > high;
      atom.source = source_span(start, tokens_[pos_ - 1]);
      return add_atom(std::move(atom));
    }

    if (equals_word(current(), "HAS") || equals_word(current(), "CONTAINS")) {
      advance();
      double mask_value = parse_constant(FieldKind::Marker);
      Atom atom;
      atom.kind = AtomKind::BitTest;
      atom.field = FieldKind::Marker;
      atom.mask = static_cast<std::uint32_t>(mask_value);
      atom.source = source_span(start, tokens_[pos_ - 1]);
      return add_atom(std::move(atom));
    }

    if (current().type == Token::Symbol && current().text == "&") {
      advance();
      double mask_value = parse_constant(FieldKind::Marker);
      std::uint32_t mask = static_cast<std::uint32_t>(mask_value);
      if (current().type == Token::Symbol &&
          (current().text == "==" || current().text == "!=" || current().text == "=")) {
        CompareOperator op = map_comparator(current());
        advance();
        double expected = parse_constant(FieldKind::Marker);
        Atom atom;
        atom.kind = AtomKind::Comparison;
        atom.field = FieldKind::Marker;
        atom.op = op;
        atom.value = expected;
        atom.mask = mask;
        atom.source = source_span(start, tokens_[pos_ - 1]);
        return add_atom(std::move(atom));
      }
      Atom atom;
      atom.kind = AtomKind::BitTest;
      atom.field = FieldKind::Marker;
      atom.mask = mask;
      atom.source = source_span(start, tokens_[pos_ - 1]);
      return add_atom(std::move(atom));
    }

    if (is_comparator_token(current())) {
      CompareOperator op = map_comparator(current());
      advance();
      double value = parse_constant(field);
      Atom atom;
      atom.kind = AtomKind::Comparison;
      atom.field = field;
      atom.op = op;
      atom.value = value;
      atom.source = source_span(start, tokens_[pos_ - 1]);
      return add_atom(std::move(atom));
    }

    Atom atom;
    atom.kind = AtomKind::TruthField;
    atom.field = field;
    atom.source = source_span(start, tokens_[pos_ - 1]);
    return add_atom(std::move(atom));
  }

  void generate_instructions(int node_index) {
    const SyntaxNode& node = expression_.nodes[node_index];
    switch (node.kind) {
      case NodeKind::Atom:
        expression_.instructions.push_back({InstructionKind::PushAtom, node.atom_index, false});
        break;
      case NodeKind::Constant:
        expression_.instructions.push_back({InstructionKind::PushConstant, -1, node.constant_value});
        break;
      case NodeKind::Not:
        generate_instructions(node.left);
        expression_.instructions.push_back({InstructionKind::Not, -1, false});
        break;
      case NodeKind::And:
        generate_instructions(node.left);
        generate_instructions(node.right);
        expression_.instructions.push_back({InstructionKind::And, -1, false});
        break;
      case NodeKind::Or:
        generate_instructions(node.left);
        generate_instructions(node.right);
        expression_.instructions.push_back({InstructionKind::Or, -1, false});
        break;
    }
  }
};

double field_value(FieldKind field, const TargetRecord& target) {
  switch (field) {
    case FieldKind::Brightness: return target.brightness;
    case FieldKind::Azimuth: {
      double value = target.azimuth;
      if (value < 0.0 || value >= 360.0) {
        value = std::fmod(value, 360.0);
        if (value < 0.0) value += 360.0;
      }
      return value;
    }
    case FieldKind::Altitude: return target.altitude;
    case FieldKind::Time: return target.time_minute;
    case FieldKind::Marker: return static_cast<double>(target.marker);
  }
  return 0.0;
}

bool compare_values(double actual, CompareOperator op, double expected) {
  switch (op) {
    case CompareOperator::GreaterEqual: return actual >= expected;
    case CompareOperator::Greater: return actual > expected;
    case CompareOperator::LessEqual: return actual <= expected;
    case CompareOperator::Less: return actual < expected;
    case CompareOperator::Equal: return actual == expected;
    case CompareOperator::NotEqual: return actual != expected;
  }
  return false;
}

}  // namespace

std::string field_name(FieldKind field) {
  switch (field) {
    case FieldKind::Brightness: return "brightness";
    case FieldKind::Azimuth: return "azimuth";
    case FieldKind::Altitude: return "altitude";
    case FieldKind::Time: return "time";
    case FieldKind::Marker: return "marker";
  }
  return "unknown";
}

std::string compare_operator_symbol(CompareOperator op) {
  switch (op) {
    case CompareOperator::GreaterEqual: return ">=";
    case CompareOperator::Greater: return ">";
    case CompareOperator::LessEqual: return "<=";
    case CompareOperator::Less: return "<";
    case CompareOperator::Equal: return "==";
    case CompareOperator::NotEqual: return "!=";
  }
  return "?";
}

void compile_expression_into(const std::string& source, Expression& output) {
  output.source = source;
  output.atoms.clear();
  output.nodes.clear();
  output.instructions.clear();
  output.root = -1;
  output.valid = false;
  output.error.clear();
  output.source = source;
  try {
    std::vector<Token> tokens = tokenize(source);
    Parser parser(source, std::move(tokens), output);
    output.root = parser.parse();
    output.valid = true;
    Parser* parser_for_codegen = &parser;
    (void)parser_for_codegen;
    // Code generation is a member of Parser to keep AST ownership local.
    // Recreate a tiny code generator through the public AST traversal below.
    std::vector<Instruction> instructions;
    auto generate = [&](auto&& self, int node_index) -> void {
      const SyntaxNode& node = output.nodes[node_index];
      switch (node.kind) {
        case NodeKind::Atom:
          instructions.push_back({InstructionKind::PushAtom, node.atom_index, false});
          break;
        case NodeKind::Constant:
          instructions.push_back({InstructionKind::PushConstant, -1, node.constant_value});
          break;
        case NodeKind::Not:
          self(self, node.left);
          instructions.push_back({InstructionKind::Not, -1, false});
          break;
        case NodeKind::And:
          self(self, node.left);
          self(self, node.right);
          instructions.push_back({InstructionKind::And, -1, false});
          break;
        case NodeKind::Or:
          self(self, node.left);
          self(self, node.right);
          instructions.push_back({InstructionKind::Or, -1, false});
          break;
      }
    };
    generate(generate, output.root);
    output.instructions = std::move(instructions);
  } catch (const std::exception& error) {
    output.valid = false;
    output.error = error.what();
    output.instructions.clear();
  }
}

Expression compile_expression(const std::string& source) {
  Expression expression;
  compile_expression_into(source, expression);
  return expression;
}

bool evaluate_atom(const Atom& atom, const TargetRecord& target) {
  switch (atom.kind) {
    case AtomKind::Constant:
      return atom.constant_value;
    case AtomKind::Comparison: {
      if (atom.field == FieldKind::Marker && atom.mask != 0) {
        std::uint32_t actual = target.marker & atom.mask;
        return compare_values(static_cast<double>(actual), atom.op, atom.value);
      }
      return compare_values(field_value(atom.field, target), atom.op, atom.value);
    }
    case AtomKind::Interval: {
      double actual = field_value(atom.field, target);
      if (atom.circular) return actual >= atom.low || actual <= atom.high;
      return actual >= atom.low && actual <= atom.high;
    }
    case AtomKind::BitTest:
      return (target.marker & atom.mask) != 0;
    case AtomKind::TruthField:
      return field_value(atom.field, target) != 0.0;
  }
  return false;
}

bool evaluate_node(const Expression& expression, int node_index, const TargetRecord& target) {
  const SyntaxNode& node = expression.nodes[node_index];
  switch (node.kind) {
    case NodeKind::Atom:
      return evaluate_atom(expression.atoms[node.atom_index], target);
    case NodeKind::Constant:
      return node.constant_value;
    case NodeKind::Not:
      return !evaluate_node(expression, node.left, target);
    case NodeKind::And:
      return evaluate_node(expression, node.left, target) &&
             evaluate_node(expression, node.right, target);
    case NodeKind::Or:
      return evaluate_node(expression, node.left, target) ||
             evaluate_node(expression, node.right, target);
  }
  return false;
}

bool evaluate_program(const Expression& expression, const TargetRecord& target,
                      std::vector<std::uint8_t>& stack) {
  if (!expression.valid || expression.root < 0) {
    throw std::runtime_error("cannot evaluate invalid expression: " + expression.error);
  }
  stack.assign(expression.instructions.size() + 2, 0);
  std::size_t sp = 0;
  for (const Instruction& instruction : expression.instructions) {
    switch (instruction.kind) {
      case InstructionKind::PushAtom:
        stack[sp++] = evaluate_atom(expression.atoms[instruction.atom_index], target) ? 1 : 0;
        break;
      case InstructionKind::PushConstant:
        stack[sp++] = instruction.value ? 1 : 0;
        break;
      case InstructionKind::Not:
        stack[sp - 1] = stack[sp - 1] ? 0 : 1;
        break;
      case InstructionKind::And:
        stack[sp - 2] = (stack[sp - 2] && stack[sp - 1]) ? 1 : 0;
        --sp;
        break;
      case InstructionKind::Or:
        stack[sp - 2] = (stack[sp - 2] || stack[sp - 1]) ? 1 : 0;
        --sp;
        break;
    }
  }
  return sp == 1 && stack[0] != 0;
}

}  // namespace nightpatrol
