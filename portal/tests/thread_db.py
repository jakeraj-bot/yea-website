"""Close thread-local Django connections after concurrent tests."""


def close_thread_db():
    from django.db import connections

    connections.close_all()
