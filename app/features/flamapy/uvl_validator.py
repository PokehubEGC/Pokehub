"""Syntax and structure validation for UVL files, independent of the web app."""

import logging
from dataclasses import dataclass
from os import PathLike
from pathlib import Path

from antlr4 import CommonTokenStream, FileStream
from antlr4.error.ErrorListener import ErrorListener
from flamapy.core.exceptions import FlamaException
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from uvl.UVLCustomLexer import UVLCustomLexer
from uvl.UVLPythonParser import UVLPythonParser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UVLDiagnostic:
    code: str
    message: str
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class UVLValidationResult:
    diagnostics: tuple[UVLDiagnostic, ...] = ()

    @property
    def accepted(self) -> bool:
        return not self.diagnostics


class _SyntaxListener(ErrorListener):
    def __init__(self):
        self.diagnostics: list[UVLDiagnostic] = []

    def syntaxError(self, recognizer, offendingSymbol, line, column, msg, e):
        # ANTLR reports grammar expectations and input tokens, not file paths.
        detail = " ".join(msg.split())[:200]
        self.diagnostics.append(UVLDiagnostic("uvl_syntax", f"Invalid UVL syntax: {detail}", line, column))


class _CheckedUVLReader(UVLReader):
    """Reuse the checked parse tree when Flamapy builds the model."""

    def set_parse_tree(self):
        # The public validator supplies the tree before calling transform().
        return None


def _nodes(tree):
    pending = [tree]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(getattr(node, "children", None) or ()))


def _problem(node, message: str) -> UVLDiagnostic:
    return UVLDiagnostic("uvl_structure", message, node.start.line, node.start.column)


def _name(node) -> str:
    return node.getText().replace('"', "")


def _check_attribute_declarations(tree) -> UVLDiagnostic | None:
    for node in _nodes(tree):
        if not isinstance(node, UVLPythonParser.AttributesContext):
            continue
        keys = set()
        for attribute in node.attribute():
            value = attribute.valueAttribute()
            if value is not None:
                key = _name(value.key())
                if key in keys:
                    return _problem(value, "An attribute is declared more than once in the same scope.")
                keys.add(key)
    return None


def _check_structure(tree, model) -> UVLDiagnostic | None:
    features = model.get_features()
    by_name = {feature.name: feature for feature in features}
    if len(by_name) != len(features):
        return UVLDiagnostic("uvl_structure", "Feature names must be unique.")

    for feature in features:
        cardinality = feature.feature_cardinality
        if cardinality.min < 0 or (cardinality.max != -1 and cardinality.max < cardinality.min):
            return UVLDiagnostic("uvl_structure", "The model contains an invalid feature cardinality.")

    for relation in model.get_relations():
        maximum = len(relation.children) if relation.card_max == -1 else relation.card_max
        if not 0 <= relation.card_min <= maximum <= len(relation.children):
            return UVLDiagnostic("uvl_structure", "The model contains an invalid group cardinality.")

    qualified_attributes = {}
    numeric_attributes = {}
    for feature in features:
        for attribute in feature.get_attributes():
            name = f"{feature.name}.{attribute.name}"
            if name in qualified_attributes or name in by_name:
                return UVLDiagnostic("uvl_structure", "A feature or attribute reference is ambiguous.")
            value = attribute.get_default_value()
            qualified_attributes[name] = value
            if type(value) in (int, float):
                numeric_attributes.setdefault(attribute.name, []).append(feature)

    for node in _nodes(tree):
        if isinstance(node, (UVLPythonParser.SumAggregateFunctionContext, UVLPythonParser.AvgAggregateFunctionContext)):
            attribute, *scope = node.reference()
            owners = numeric_attributes.get(_name(attribute), ())
            if not owners:
                return _problem(attribute, "The aggregate requires the name of a numeric attribute.")
            if scope:
                root = by_name.get(_name(scope[0]))
                if root is None:
                    return _problem(scope[0], "The aggregate scope must refer to a feature.")
                pending = [root]
                while pending:
                    feature = pending.pop()
                    if any(feature is owner for owner in owners):
                        break
                    pending.extend(feature.get_children())
                else:
                    return _problem(attribute, "The aggregate scope contains no matching numeric attribute.")
        elif isinstance(node, UVLPythonParser.StringAggregateFunctionContext):
            reference = node.reference()
            name = _name(reference)
            feature = by_name.get(name)
            if not ((feature is not None and feature.is_string()) or isinstance(qualified_attributes.get(name), str)):
                return _problem(reference, "The length function requires a string feature or attribute.")
        elif isinstance(node, UVLPythonParser.NumericAggregateFunctionContext):
            reference = node.reference()
            name = _name(reference)
            feature = by_name.get(name)
            if not (
                (feature is not None and feature.is_numerical()) or type(qualified_attributes.get(name)) in (int, float)
            ):
                return _problem(reference, "This function requires a numeric feature or attribute.")
        elif isinstance(node, UVLPythonParser.ReferenceContext):
            parent = node.parentCtx
            name = _name(node)
            if isinstance(parent, UVLPythonParser.LiteralConstraintContext):
                if name not in by_name and not isinstance(qualified_attributes.get(name), bool):
                    return _problem(node, "The model references an unknown feature or Boolean attribute.")
            elif isinstance(parent, UVLPythonParser.LiteralExpressionContext):
                if name not in by_name and name not in qualified_attributes:
                    return _problem(node, "The model references an unknown feature or attribute.")
    return None


def validate_uvl(path: str | PathLike) -> UVLValidationResult:
    """Return syntax and structure diagnostics without resolving imports or running SAT.

    Diagnostic lines are one-based and columns zero-based, as reported by ANTLR.
    """
    try:
        path = str(Path(path).absolute())
        listener = _SyntaxListener()
        lexer = UVLCustomLexer(FileStream(path, encoding="utf-8"))
        lexer.removeErrorListeners()
        lexer.addErrorListener(listener)
        parser = UVLPythonParser(CommonTokenStream(lexer))
        parser.removeErrorListeners()
        parser.addErrorListener(listener)
        tree = parser.featureModel()
        if listener.diagnostics:
            return UVLValidationResult(tuple(listener.diagnostics))

        imports = tree.imports()
        if imports is not None:
            return UVLValidationResult(
                (
                    UVLDiagnostic(
                        "uvl_imports_unsupported",
                        "Importing UVL models with dependencies is not supported yet.",
                        imports.start.line,
                        imports.start.column,
                    ),
                )
            )
        if tree.features() is None or tree.features().feature() is None:
            return UVLValidationResult((UVLDiagnostic("uvl_structure", "The model must have a root feature."),))

        problem = _check_attribute_declarations(tree)
        if problem:
            return UVLValidationResult((problem,))
        reader = _CheckedUVLReader(path)
        reader.parse_tree = tree
        problem = _check_structure(tree, reader.transform())
        return UVLValidationResult((problem,) if problem else ())
    except UnicodeDecodeError:
        diagnostic = UVLDiagnostic("uvl_encoding", "The UVL file must be UTF-8 encoded.")
    except OSError:
        diagnostic = UVLDiagnostic("uvl_read_error", "The UVL file could not be read.")
    except NotImplementedError:
        diagnostic = UVLDiagnostic("uvl_unsupported", "The UVL model uses a feature unsupported by Flamapy.")
    except (FlamaException, ValueError):
        diagnostic = UVLDiagnostic("uvl_structure", "Flamapy could not interpret the UVL model structure.")
    except Exception:
        logger.exception("Unexpected UVL validation error")
        diagnostic = UVLDiagnostic("uvl_internal_error", "An internal error occurred while validating the UVL model.")
    return UVLValidationResult((diagnostic,))
