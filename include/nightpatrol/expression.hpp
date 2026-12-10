#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "nightpatrol/model.hpp"

namespace nightpatrol {

enum class FieldKind { Brightness, Azimuth, Altitude, Time, Marker };

enum class AtomKind {
  Comparison,
  Interval,
  BitTest,
  TruthField,
  Constant
};

enum class CompareOperator {
  GreaterEqual,
  Greater,
  LessEqual,
  Less,
  Equal,
  NotEqual
};

struct Atom {
  AtomKind kind = AtomKind::Comparison;
  FieldKind field = FieldKind::Brightness;
  CompareOperator op = CompareOperator::GreaterEqual;
  double value = 0.0;
  double low = 0.0;
  double high = 0.0;
  bool circular = false;
  std::uint32_t mask = 0;
  bool constant_value = false;
  std::string source;
};

enum class NodeKind { Atom, Constant, Not, And, Or };

struct SyntaxNode {
  NodeKind kind = NodeKind::Atom;
  int atom_index = -1;
  int left = -1;
  int right = -1;
  bool constant_value = false;
};

enum class InstructionKind { PushAtom, PushConstant, Not, And, Or };

struct Instruction {
  InstructionKind kind = InstructionKind::PushAtom;
  int atom_index = -1;
  bool value = false;
};

struct Expression {
  std::string source;
  std::vector<Atom> atoms;
  std::vector<SyntaxNode> nodes;
  std::vector<Instruction> instructions;
  int root = -1;
  bool valid = false;
  std::string error;
};

Expression compile_expression(const std::string& source);
void compile_expression_into(const std::string& source, Expression& output);

bool evaluate_atom(const Atom& atom, const TargetRecord& target);
bool evaluate_node(const Expression& expression, int node_index, const TargetRecord& target);

std::string field_name(FieldKind field);
std::string compare_operator_symbol(CompareOperator op);

}  // namespace nightpatrol
