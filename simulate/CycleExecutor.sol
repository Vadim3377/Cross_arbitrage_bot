// SPDX-License-Identifier: MIT
// Executes one arbitrage cycle hop by hop, for simulation only.
//
// It is never deployed. simulate/run.py places this bytecode at a fixed
// address with eth_call's state override, gives that address its WETH
// balance with a storage override on WETH9, and calls run(). Nothing is
// sent on-chain; the result is what the cycle would do at that block.
pragma solidity 0.8.28;

interface IERC20 {
    function balanceOf(address owner) external view returns (uint256);
}

interface IV2Pair {
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 timestamp);
}

contract CycleExecutor {
    // One swap. zeroForOne: tokenIn is the pool's token0.
    struct Hop {
        address pool;
        address tokenIn;
        address tokenOut;
        bool zeroForOne;
        bool isV3;
    }

    // Uniswap V3 TickMath.MIN_SQRT_RATIO + 1 and MAX_SQRT_RATIO - 1 (the
    // ratios at ticks -887272 and 887272, as TickMath computes them; the
    // test suite recomputes both). A swap with these limits runs until the
    // input is spent, crossing ticks as needed, instead of stopping at a price.
    uint160 internal constant MIN_SQRT_RATIO_PLUS_1 = 4295128740;
    uint160 internal constant MAX_SQRT_RATIO_MINUS_1 = 1461446703485210103287273052203988822378723970341;

    // The V3 pool we are swapping in right now, and the token we pay it in.
    // Only that pool may call uniswapV3SwapCallback, and only during its swap.
    // Transient storage (EIP-1153, 100 gas per access, cleared after the
    // transaction): ordinary storage would add about 44,000 gas of first
    // writes per V3 hop to the measured gas, and refunds are not visible to gasleft().
    address private transient activePool;
    address private transient activeToken;

    // Hop `hop` failed; `reason` is the failing call's revert data, verbatim.
    error HopFailed(uint256 hop, bytes reason);

    // Runs the hops in order, starting with amountIn of hops[0].tokenIn.
    // Returns the start token balance at the end, each hop's output, the gas
    // each hop used (gasleft() before minus after, measured here), and the
    // gas of the whole loop.
    function run(Hop[] calldata hops, uint256 amountIn)
        external
        returns (uint256 finalBalance, uint256[] memory hopOut, uint256[] memory hopGas, uint256 totalGas)
    {
        uint256 gasAtStart = gasleft();
        hopOut = new uint256[](hops.length);
        hopGas = new uint256[](hops.length);
        uint256 amount = amountIn;
        for (uint256 i = 0; i < hops.length; i++) {
            uint256 gasBefore = gasleft();
            // The amount out is measured as our balance change, so a token
            // that takes a transfer fee shows up as a smaller output.
            uint256 balanceBefore = IERC20(hops[i].tokenOut).balanceOf(address(this));
            if (hops[i].isV3) {
                swapV3(i, hops[i], amount);
            } else {
                swapV2(i, hops[i], amount);
            }
            amount = IERC20(hops[i].tokenOut).balanceOf(address(this)) - balanceBefore;
            hopOut[i] = amount;
            hopGas[i] = gasBefore - gasleft();
        }
        finalBalance = IERC20(hops[hops.length - 1].tokenOut).balanceOf(address(this));
        totalGas = gasAtStart - gasleft();
    }

    // V2 / SushiSwap: send the input to the pair, then ask for the output.
    function swapV2(uint256 i, Hop calldata hop, uint256 amount) internal {
        pay(i, hop.tokenIn, hop.pool, amount);
        // What the pair actually received (less than `amount` for a fee-on-transfer token).
        (uint112 reserve0, uint112 reserve1, ) = IV2Pair(hop.pool).getReserves();
        uint256 reserveIn = reserve1;
        uint256 reserveOut = reserve0;
        if (hop.zeroForOne) {
            reserveIn = reserve0;
            reserveOut = reserve1;
        }
        uint256 received = IERC20(hop.tokenIn).balanceOf(hop.pool) - reserveIn;
        // getAmountOut with the pair's 0.3% fee, rounded down as the pair does.
        uint256 out = (received * 997 * reserveOut) / (reserveIn * 1000 + received * 997);
        uint256 amount0Out = out;
        uint256 amount1Out = 0;
        if (hop.zeroForOne) {
            amount0Out = 0;
            amount1Out = out;
        }
        bytes memory data = abi.encodeWithSignature(
            "swap(uint256,uint256,address,bytes)", amount0Out, amount1Out, address(this), bytes(""));
        callOrRevert(i, hop.pool, data);
    }

    // V3: exact-input swap; the pool calls back for payment.
    function swapV3(uint256 i, Hop calldata hop, uint256 amount) internal {
        uint160 limit = MAX_SQRT_RATIO_MINUS_1;
        if (hop.zeroForOne) {
            limit = MIN_SQRT_RATIO_PLUS_1;
        }
        activePool = hop.pool;
        activeToken = hop.tokenIn;
        bytes memory data = abi.encodeWithSignature(
            "swap(address,bool,int256,uint160,bytes)", address(this), hop.zeroForOne, int256(amount), limit, bytes(""));
        callOrRevert(i, hop.pool, data);
        activePool = address(0);
    }

    // Called by the V3 pool inside swap(): pay what we owe it (the positive delta).
    function uniswapV3SwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata) external {
        require(msg.sender == activePool, "callback from unexpected pool");
        uint256 owed = uint256(amount1Delta);
        if (amount0Delta > 0) {
            owed = uint256(amount0Delta);
        }
        pay(type(uint256).max, activeToken, msg.sender, owed);
    }

    // ERC-20 transfer that also accepts tokens returning nothing (USDT).
    function pay(uint256 i, address token, address to, uint256 amount) internal {
        bytes memory data = abi.encodeWithSignature("transfer(address,uint256)", to, amount);
        bytes memory result = callOrRevert(i, token, data);
        if (result.length > 0 && !abi.decode(result, (bool))) {
            revert HopFailed(i, bytes("transfer returned false"));
        }
    }

    // Low-level call; on failure, revert with the hop number and the callee's
    // revert data unchanged, so the caller sees the reason verbatim. Inside a
    // V3 callback (i = max) the raw revert data is passed up instead: the
    // pool's swap() then fails with it, and swapV3's callOrRevert wraps it once.
    function callOrRevert(uint256 i, address target, bytes memory data) internal returns (bytes memory) {
        (bool ok, bytes memory result) = target.call(data);
        if (!ok) {
            if (i == type(uint256).max) {
                assembly {
                    revert(add(result, 32), mload(result))
                }
            }
            revert HopFailed(i, result);
        }
        return result;
    }
}
