"""Fixture: a small Python module exercising functions, classes, methods, decorators."""


def sum_first_n(n):
    total = 0
    for i in range(n):
        total += i
    return total


def greet(name):
    return f"hello {name}"


class AuthService:
    def __init__(self, store):
        self.store = store

    def login(self, user, password):
        return self.store.check(user, password)

    @staticmethod
    def normalize(value):
        return value.strip().lower()


def _unused_helper():
    return 42
