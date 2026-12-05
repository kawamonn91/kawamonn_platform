import { Test, TestingModule } from '@nestjs/testing';
import { Logger } from '@nestjs/common';
import { EventEmitter } from 'events';
import * as fs from 'fs';
import { SANDBOX_NETWORK, SshService } from './ssh.service';
import { PrismaService } from '../prisma/prisma.service';

jest.mock('dockerode', () =>
  jest.fn().mockImplementation(() => ({
    getContainer: jest.fn(),
    createContainer: jest.fn(),
    getNetwork: jest.fn(),
    createNetwork: jest.fn(),
    getImage: jest.fn(),
  })),
);

const mockPrisma = {
  user: { findUnique: jest.fn() },
  sshContainer: {
    findFirst: jest.fn(),
    findMany: jest.fn(),
    create: jest.fn(),
    update: jest.fn(),
    deleteMany: jest.fn(),
  },
};

const notFound = () =>
  Object.assign(new Error('no such object'), { statusCode: 404 });

describe('SshService', () => {
  let service: SshService;
  let docker: any;
  let existsSpy: jest.SpyInstance;

  beforeAll(() => {
    jest.spyOn(Logger.prototype, 'warn').mockImplementation(() => undefined);
  });

  beforeEach(async () => {
    jest.clearAllMocks();
    const module: TestingModule = await Test.createTestingModule({
      providers: [SshService, { provide: PrismaService, useValue: mockPrisma }],
    }).compile();

    service = module.get<SshService>(SshService);
    docker = (service as any).docker;
    // ホストの実ディレクトリを作らないよう、存在チェックを常に true にする
    existsSpy = jest.spyOn(fs, 'existsSync').mockReturnValue(true);
    mockPrisma.user.findUnique.mockResolvedValue({ role: 'user' });
    mockPrisma.sshContainer.findMany.mockResolvedValue([]);
    mockPrisma.sshContainer.create.mockResolvedValue({});
    docker.getNetwork.mockReturnValue({
      inspect: jest.fn().mockResolvedValue({}),
    });
    docker.createContainer.mockResolvedValue({
      start: jest.fn().mockResolvedValue(undefined),
    });
    docker.getImage.mockReturnValue({
      inspect: jest.fn().mockResolvedValue({ Id: 'sha256:current' }),
    });
  });
  afterEach(() => existsSpy.mockRestore());

  describe('provisionContainer', () => {
    it('ポートを公開せず、backend の UID と UTF-8 の locale を渡し、sshd ではなく待機だけさせる', async () => {
      const name = await service.provisionContainer('alice');

      expect(name).toMatch(/^kawamonn-ssh-alice-[0-9a-f]{6}$/);
      const opts = docker.createContainer.mock.calls[0][0];
      expect(opts.HostConfig.PortBindings).toBeUndefined();
      // コンテナの起動時に、backend の UID へホームの読み書きを許可させる(entrypoint.sh)
      expect(opts.Env).toContain(`BACKEND_UID=${process.getuid!()}`);
      expect(opts.Env).toContain('LANG=C.UTF-8');
      expect(opts.Env.some((e: string) => e.startsWith('PUBLIC_KEY'))).toBe(
        false,
      );
      expect(opts.Cmd).toEqual(['sleep', 'infinity']);
      expect(opts.HostConfig.Init).toBe(true);
      expect(opts.HostConfig.PidsLimit).toBe(256);
      expect(opts.HostConfig.SecurityOpt).toEqual(['no-new-privileges:true']);
      expect(opts.HostConfig.Tmpfs).toEqual({
        '/tmp': 'rw,noexec,nosuid,nodev,size=128m',
        '/var/tmp': 'rw,noexec,nosuid,nodev,size=64m',
      });
      expect(opts.HostConfig.Binds).toEqual([
        expect.stringMatching(/\/users\/alice:\/home\/alice:rw$/),
      ]);
      expect(mockPrisma.sshContainer.create).toHaveBeenCalledWith({
        data: expect.objectContaining({
          username: 'alice',
          container_id: name,
          cpu_limit: '0.5',
          memory_limit: '512m',
        }),
      });
    });

    it('以前のコンテナと記録を消してから作る', async () => {
      const old = { remove: jest.fn().mockResolvedValue(undefined) };
      docker.getContainer.mockReturnValue(old);
      mockPrisma.sshContainer.findMany.mockResolvedValue([
        { id: 'r1', container_id: 'old-1' },
        { id: 'r2', container_id: 'old-2' },
      ]);

      await service.provisionContainer('alice');

      expect(old.remove).toHaveBeenCalledTimes(2);
      expect(mockPrisma.sshContainer.deleteMany).toHaveBeenCalledWith({
        where: { id: { in: ['r1', 'r2'] } },
      });
      expect(docker.createContainer).toHaveBeenCalledTimes(1);
    });

    it('DB にいない利用者には作らない', async () => {
      mockPrisma.user.findUnique.mockResolvedValue(null);
      await expect(service.provisionContainer('ghost')).rejects.toThrow(
        'Account not found',
      );
      expect(docker.createContainer).not.toHaveBeenCalled();
    });

    it.each(['..', '.', '-rf', 'a/b', '0', '12345'])(
      'パスにならない利用者名は通さない: %j',
      async (name) => {
        await expect(service.provisionContainer(name)).rejects.toThrow();
        expect(docker.createContainer).not.toHaveBeenCalled();
      },
    );
  });

  describe('removeUserContainers', () => {
    it('Docker から消えていたコンテナの記録も消し、消せなかったものの記録は残す', async () => {
      docker.getContainer.mockImplementation((id: string) => ({
        remove: jest
          .fn()
          .mockImplementation(() =>
            id === 'gone'
              ? Promise.reject(notFound())
              : id === 'stuck'
                ? Promise.reject(new Error('device busy'))
                : Promise.resolve(),
          ),
      }));
      mockPrisma.sshContainer.findMany.mockResolvedValue([
        { id: 'r1', container_id: 'ok' },
        { id: 'r2', container_id: 'gone' },
        { id: 'r3', container_id: 'stuck' },
        { id: 'r4', container_id: null },
      ]);

      await service.removeUserContainers('alice');

      expect(mockPrisma.sshContainer.deleteMany).toHaveBeenCalledWith({
        where: { id: { in: ['r1', 'r2', 'r4'] } },
      });
    });
  });

  describe('端末のコンテナ専用のネットワーク', () => {
    it('コンテナは専用のネットワークに入れ、公開の DNS を使う', async () => {
      await service.provisionContainer('alice');
      const opts = docker.createContainer.mock.calls[0][0];
      expect(opts.HostConfig.NetworkMode).toBe(SANDBOX_NETWORK);
      expect(opts.HostConfig.Dns).toEqual(['1.1.1.1', '1.0.0.1']);
      // ホストの検索ドメイン（サーバー側の内部の DNS 名）を写さない
      expect(opts.HostConfig.DnsSearch).toEqual(['.']);
      expect(docker.createNetwork).not.toHaveBeenCalled();
    });

    it('ネットワークが無ければ、決まった名前・範囲で、コンテナ同士の通信を止めて作る', async () => {
      docker.getNetwork.mockReturnValue({
        inspect: jest.fn().mockRejectedValue(notFound()),
      });
      await service.provisionContainer('alice');
      expect(docker.createNetwork).toHaveBeenCalledWith(
        expect.objectContaining({
          Name: SANDBOX_NETWORK,
          IPAM: { Config: [{ Subnet: '172.30.0.0/24' }] },
          Options: {
            'com.docker.network.bridge.name': 'kw-sandbox',
            'com.docker.network.bridge.enable_icc': 'false',
          },
        }),
      );
    });
  });

  describe('ensureContainerRunning', () => {
    let waitForUser: jest.SpyInstance;
    beforeEach(() => {
      waitForUser = jest
        .spyOn(service as any, 'waitForUser')
        .mockResolvedValue(undefined);
    });

    it('専用のネットワークに入っていない以前のコンテナは、消して作り直す', async () => {
      const old = {
        inspect: jest.fn().mockResolvedValue({
          State: { Status: 'running' },
          NetworkSettings: { Networks: { bridge: {} } },
        }),
        remove: jest.fn().mockResolvedValue(undefined),
        start: jest.fn(),
      };
      docker.getContainer.mockReturnValue(old);
      mockPrisma.sshContainer.findFirst.mockResolvedValue({
        id: '1',
        container_id: 'old',
      });
      mockPrisma.sshContainer.findMany.mockResolvedValue([
        { id: '1', container_id: 'old' },
      ]);

      const name = await service.ensureContainerRunning('alice');
      expect(name).toMatch(/^kawamonn-ssh-alice-/);
      expect(old.remove).toHaveBeenCalledWith({ force: true });
      expect(docker.createContainer).toHaveBeenCalledTimes(1);
      // 作ったコンテナの中に利用者ができるまで待ってから返す
      expect(waitForUser).toHaveBeenCalledWith(name, 'alice');
    });

    it('専用のネットワークに入っている停止中のコンテナは、そのまま起動する', async () => {
      const existing = {
        inspect: jest.fn().mockResolvedValue({
          State: { Status: 'exited' },
          NetworkSettings: { Networks: { [SANDBOX_NETWORK]: {} } },
          HostConfig: { DnsSearch: ['.'] },
        }),
        remove: jest.fn(),
        start: jest.fn().mockResolvedValue(undefined),
      };
      docker.getContainer.mockReturnValue(existing);
      mockPrisma.sshContainer.findFirst.mockResolvedValue({
        id: '1',
        container_id: 'kept',
      });

      await expect(service.ensureContainerRunning('alice')).resolves.toBe(
        'kept',
      );
      expect(existing.start).toHaveBeenCalled();
      expect(existing.remove).not.toHaveBeenCalled();
      expect(docker.createContainer).not.toHaveBeenCalled();
      expect(waitForUser).toHaveBeenCalledWith('kept', 'alice');
    });

    it('動いているコンテナは、そのまま使う(待たない)', async () => {
      docker.getContainer.mockReturnValue({
        inspect: jest.fn().mockResolvedValue({
          State: { Status: 'running' },
          NetworkSettings: { Networks: { [SANDBOX_NETWORK]: {} } },
          HostConfig: { DnsSearch: ['.'] },
        }),
      });
      mockPrisma.sshContainer.findFirst.mockResolvedValue({
        id: '1',
        container_id: 'live',
      });
      await expect(service.ensureContainerRunning('alice')).resolves.toBe(
        'live',
      );
      expect(waitForUser).not.toHaveBeenCalled();
    });

    it('検索ドメインを外す前に作ったコンテナは、消して作り直す', async () => {
      const old = {
        inspect: jest.fn().mockResolvedValue({
          Image: 'sha256:current',
          State: { Status: 'running' },
          NetworkSettings: { Networks: { [SANDBOX_NETWORK]: {} } },
          HostConfig: { DnsSearch: null },
        }),
        remove: jest.fn().mockResolvedValue(undefined),
      };
      docker.getContainer.mockReturnValue(old);
      mockPrisma.sshContainer.findFirst.mockResolvedValue({
        id: '1',
        container_id: 'old',
      });
      mockPrisma.sshContainer.findMany.mockResolvedValue([
        { id: '1', container_id: 'old' },
      ]);

      const name = await service.ensureContainerRunning('alice');

      expect(name).toMatch(/^kawamonn-ssh-alice-/);
      expect(old.remove).toHaveBeenCalledWith({ force: true });
      expect(docker.createContainer).toHaveBeenCalledTimes(1);
    });

    describe('イメージが作り直されたとき', () => {
      const runningOn = (image: string) => ({
        inspect: jest.fn().mockResolvedValue({
          Image: image,
          State: { Status: 'running' },
          NetworkSettings: { Networks: { [SANDBOX_NETWORK]: {} } },
          HostConfig: { DnsSearch: ['.'] },
        }),
        remove: jest.fn().mockResolvedValue(undefined),
      });
      beforeEach(() => {
        mockPrisma.sshContainer.findFirst.mockResolvedValue({
          id: '1',
          container_id: 'live',
        });
        mockPrisma.sshContainer.findMany.mockResolvedValue([
          { id: '1', container_id: 'live' },
        ]);
      });

      it('古いイメージで作ったコンテナは、消して今のイメージで作り直す', async () => {
        const old = runningOn('sha256:old');
        docker.getContainer.mockReturnValue(old);

        const name = await service.ensureContainerRunning('alice');

        expect(name).toMatch(/^kawamonn-ssh-alice-/);
        expect(old.remove).toHaveBeenCalledWith({ force: true });
        expect(docker.createContainer).toHaveBeenCalledTimes(1);
        expect(waitForUser).toHaveBeenCalledWith(name, 'alice');
      });

      it('今のイメージで作ったコンテナは、そのまま使う', async () => {
        const live = runningOn('sha256:current');
        docker.getContainer.mockReturnValue(live);

        await expect(service.ensureContainerRunning('alice')).resolves.toBe(
          'live',
        );
        expect(live.remove).not.toHaveBeenCalled();
        expect(docker.createContainer).not.toHaveBeenCalled();
      });

      it('イメージを確かめられないときは、作り直さずに今のコンテナを使う', async () => {
        const live = runningOn('sha256:old');
        docker.getContainer.mockReturnValue(live);
        docker.getImage.mockReturnValue({
          inspect: jest.fn().mockRejectedValue(notFound()),
        });

        await expect(service.ensureContainerRunning('alice')).resolves.toBe(
          'live',
        );
        expect(docker.createContainer).not.toHaveBeenCalled();
      });
    });

    it('同じ利用者について同時に呼ばれても、コンテナは1つだけ作る', async () => {
      mockPrisma.sshContainer.findFirst.mockResolvedValue(null);

      const [a, b] = await Promise.all([
        service.ensureContainerRunning('alice'),
        service.ensureContainerRunning('alice'),
      ]);

      expect(a).toBe(b);
      expect(docker.createContainer).toHaveBeenCalledTimes(1);
      // 終わったあとは、次の呼び出しで改めて確かめる
      await service.ensureContainerRunning('alice');
      expect(mockPrisma.sshContainer.findFirst).toHaveBeenCalledTimes(2);
    });
  });

  describe('waitForUser', () => {
    function execReturning(exitCode: number) {
      return {
        start: jest.fn().mockImplementation(async () => {
          const stream = Object.assign(new EventEmitter(), {
            resume: () => setImmediate(() => stream.emit('end')),
          });
          return stream;
        }),
        inspect: jest.fn().mockResolvedValue({ ExitCode: exitCode }),
      };
    }

    it('コンテナの中に利用者ができるまで(id が成功するまで)待つ', async () => {
      const exec = jest
        .fn()
        .mockResolvedValueOnce(execReturning(1))
        .mockResolvedValueOnce(execReturning(1))
        .mockResolvedValueOnce(execReturning(0));
      docker.getContainer.mockReturnValue({ exec });

      await (service as any).waitForUser('c1', 'alice', 5000);

      expect(exec).toHaveBeenCalledTimes(3);
      expect(exec).toHaveBeenCalledWith(
        expect.objectContaining({ Cmd: ['id', '-u', 'alice'] }),
      );
    });

    it('時間内にできなければ失敗にする', async () => {
      docker.getContainer.mockReturnValue({
        exec: jest.fn().mockResolvedValue(execReturning(1)),
      });
      await expect(
        (service as any).waitForUser('c1', 'alice', 500),
      ).rejects.toThrow('did not become ready');
    });
  });

  describe('createExecSession', () => {
    it('数値ユーザー名の UID 誤認を防ぐため常に固定 UID/GID 70000:70000 で exec する', async () => {
      const fakeStream = new EventEmitter();
      const fakeExec = {
        start: jest.fn().mockResolvedValue(fakeStream),
        resize: jest.fn().mockResolvedValue(undefined),
      };
      const execFn = jest.fn().mockResolvedValue(fakeExec);
      docker.getContainer.mockReturnValue({ exec: execFn });

      await service.createExecSession('c1', 'alice', 80, 24);

      expect(execFn).toHaveBeenCalledWith(
        expect.objectContaining({
          User: '70000:70000',
          WorkingDir: '/home/alice',
        }),
      );
    });
  });
});
