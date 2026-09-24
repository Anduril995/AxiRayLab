"""源码与冻结发行共用角色入口。"""
import sys


def main():
    role = sys.argv[1] if len(sys.argv) > 1 else 'gui'
    if role == 'service':
        from axiraylab.service import main
    elif role == 'compute':
        from axiraylab.compute.worker import main
    elif role == 'gui':
        from axiraylab.gui import main
    else:
        from axiraylab.cli import main
    return main()


if __name__ == '__main__':
    sys.exit(main())
